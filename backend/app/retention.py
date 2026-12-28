"""按交接日期永久清理过期历史；不采集、不推送、不复制被删除的正文。"""
from contextlib import contextmanager
from datetime import datetime, timedelta
import sqlite3

from .errors import DomainError
from .integrations.duty import CST
from .locking import try_leader_lock

BATCH_SIZE = 100
SCAN_SECONDS = 3600
SETTINGS_DELAY_SECONDS = 60
FAILURE_MESSAGE = "历史清理未能完成，已完成批次保留结果，其余记录未更改；请检查本地数据库后重试。"
PROTECTED_SQL = """(EXISTS(SELECT 1 FROM deliveries d WHERE d.handover_id=h.id AND d.status='sending')
                    OR EXISTS(SELECT 1 FROM reminder_schedules r WHERE r.handover_id=h.id AND r.state='sending'))"""


def timestamp(value):
    return value.isoformat(timespec="seconds")


class HistoryRetentionService:
    def __init__(self, service, clock=None):
        self.service, self.store = service, service.store
        self.clock = clock or (lambda: datetime.now(CST))

    def _now(self):
        return self.clock().astimezone(CST)

    @staticmethod
    def _settings(connection):
        row = connection.execute("SELECT enabled,retention_days,version,updated_at FROM retention_settings WHERE id=1").fetchone()
        return dict(dict(row), enabled=bool(row["enabled"])) if row else {
            "enabled": True, "retention_days": 14, "version": 0, "updated_at": None}

    def _describe(self, connection):
        settings = self._settings(connection)
        cutoff = (self._now().date() - timedelta(days=settings["retention_days"] - 1)).isoformat()
        counts = connection.execute("SELECT COUNT(*) AS total,COALESCE(SUM(" + PROTECTED_SQL + "),0) AS protected "
                                    "FROM handovers h WHERE h.handover_date<?", (cutoff,)).fetchone()
        state = connection.execute("SELECT * FROM retention_state WHERE id=1").fetchone()
        worker = self.service.auto_collection.worker_status(connection)
        message = state["message"] if state and state["message"] else "尚无自动清理执行记录。"
        if not settings["enabled"]:
            message = "自动清理已关闭，现有历史记录保留。"
        elif state and state["run_started_at"]:
            message = ("正在分批清理到期记录，发送中的记录暂缓删除。" if worker["status"] == "online" else
                       "上次清理尚未完成，当前运行状态未确认。")
        elif not state or not state["last_run_at"]:
            message = "尚无自动清理执行记录。"
        return dict(settings, cutoff_date=cutoff, eligible_count=counts["total"] - counts["protected"],
                    protected_count=counts["protected"], worker=worker,
                    last_run_at=state["last_run_at"] if state else None,
                    last_deleted_count=state["last_deleted_count"] if state else 0,
                    last_skipped_count=state["last_skipped_count"] if state else 0,
                    next_due_at=state["next_due_at"] if state and settings["enabled"] else None, message=message)

    def settings(self):
        try:
            with self.store.connection() as connection:
                return self._describe(connection)
        except (sqlite3.Error, OSError, ValueError):
            raise DomainError("历史清理设置暂不可用，请检查本地数据库后重试", 503, "RETENTION_UNAVAILABLE") from None

    def update_settings(self, body):
        now = self._now()
        try:
            with self.store.connection(write=True) as connection:
                current = self._settings(connection)
                if current["version"] != body.expected_version:
                    raise DomainError("历史保留设置已被更新，请重新读取后再保存", 409, "STALE_SETTINGS")
                connection.execute("INSERT INTO retention_settings(id,enabled,retention_days,version,updated_at) VALUES(1,?,?,?,?) "
                                   "ON CONFLICT(id) DO UPDATE SET enabled=excluded.enabled,retention_days=excluded.retention_days,"
                                   "version=excluded.version,updated_at=excluded.updated_at",
                                   (int(body.enabled), body.retention_days, current["version"] + 1, timestamp(now)))
                due = timestamp(now + timedelta(seconds=SETTINGS_DELAY_SECONDS)) if body.enabled else None
                connection.execute("INSERT INTO retention_state(id,next_due_at,message) VALUES(1,?,?) "
                                   "ON CONFLICT(id) DO UPDATE SET next_due_at=excluded.next_due_at,run_started_at=NULL,message=excluded.message",
                                   (due, "保留设置已保存，本次保存未删除记录。" if body.enabled else
                                    "自动清理已关闭，现有历史记录保留。"))
                return self._describe(connection)
        except (sqlite3.Error, OSError, ValueError):
            raise DomainError("历史保留设置保存失败，未执行清理，请稍后重试", 503, "RETENTION_UNAVAILABLE") from None

    @contextmanager
    def _leader_lock(self):
        database = self.store.path.resolve()
        with try_leader_lock(database.with_name(database.name + ".retention-worker.lock")) as acquired:
            yield acquired

    @staticmethod
    def _remove_records(connection, ids):
        slots = ",".join("?" for _ in ids)
        tables = {row["name"] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        # These are the two retired tables verified in the previous schema.
        # Do not discover and delete arbitrary user tables by column/FK names.
        if "reason_reviews" in tables:
            if "reason_review_events" in tables:
                connection.execute("DELETE FROM reason_review_events WHERE review_id IN "
                                   "(SELECT id FROM reason_reviews WHERE handover_id IN (" + slots + "))", ids)
            connection.execute("DELETE FROM reason_reviews WHERE handover_id IN (" + slots + ")", ids)
        for table in ("brief_images", "reminder_schedules", "deliveries", "events", "snapshots", "round_history"):
            if table in tables:
                connection.execute("DELETE FROM " + table + " WHERE handover_id IN (" + slots + ")", ids)
        connection.execute("DELETE FROM handovers WHERE id IN (" + slots + ")", ids)

    def _finish(self, version, *, interrupted=False, failed=False):
        now = self._now()
        with self.store.connection(write=True) as connection:
            settings = self._settings(connection)
            state = connection.execute("SELECT * FROM retention_state WHERE id=1").fetchone()
            if state is None:
                return 0, 0, FAILURE_MESSAGE if failed else "本轮未执行清理。"
            changed = settings["version"] != version
            due = state["next_due_at"] if changed else (
                timestamp(now + timedelta(seconds=0 if interrupted and not failed else SCAN_SECONDS)) if settings["enabled"] else None)
            message = (FAILURE_MESSAGE if failed else "保留配置已变更，本轮清理已停止，后续按新设置执行。" if changed else
                       "本轮清理已暂停，剩余记录将在下次后台扫描继续处理。" if interrupted else
                       "本轮永久删除 {} 条到期记录，{} 条发送中记录暂缓，下次扫描重试。".format(
                           state["last_deleted_count"], state["last_skipped_count"]))
            connection.execute("UPDATE retention_state SET run_started_at=NULL,last_run_at=?,next_due_at=?,message=? WHERE id=1",
                               (timestamp(now), due, message))
            return state["last_deleted_count"], state["last_skipped_count"], message

    def tick(self, should_stop=None):
        result = {"ran": False, "deleted": 0, "skipped": 0, "status": None, "message": "本轮尚未到清理时间或已停用。"}
        try:
            with self._leader_lock() as leader:
                if not leader or should_stop and should_stop():
                    return result
                return self._tick_locked(result, should_stop)
        except (sqlite3.Error, OSError, ValueError):
            return dict(result, status="error", message=FAILURE_MESSAGE)

    def _tick_locked(self, result, should_stop):
        version = None
        try:
            now = self._now()
            with self.store.connection(write=True) as connection:
                settings = self._settings(connection)
                state = connection.execute("SELECT * FROM retention_state WHERE id=1").fetchone()
                if not settings["enabled"] or (state and not state["run_started_at"] and state["next_due_at"] and
                                               datetime.fromisoformat(state["next_due_at"]) > now):
                    return result
                version = settings["version"]
                cutoff = (now.date() - timedelta(days=settings["retention_days"] - 1)).isoformat()
                self.service.auto_collection._heartbeat(connection)
                connection.execute("INSERT INTO retention_state(id,run_started_at,last_run_at,last_deleted_count,last_skipped_count,message) "
                                   "VALUES(1,?,?,0,0,?) ON CONFLICT(id) DO UPDATE SET run_started_at=excluded.run_started_at,"
                                   "last_run_at=excluded.last_run_at,last_deleted_count=0,last_skipped_count=0,message=excluded.message",
                                   (timestamp(now), timestamp(now), "后台正在分批清理到期历史，发送中的记录暂缓删除。"))
            result["ran"] = True
            cursor = None
            interrupted = False
            while True:
                if should_stop and should_stop():
                    interrupted = True
                    break
                with self.store.connection(write=True) as connection:
                    current = self._settings(connection)
                    if not current["enabled"] or current["version"] != version:
                        interrupted = True
                        break
                    self.service.auto_collection._heartbeat(connection)
                    clause = " AND (h.handover_date>? OR (h.handover_date=? AND h.id>?))" if cursor else ""
                    args = [cutoff] + ([cursor[0], cursor[0], cursor[1]] if cursor else []) + [BATCH_SIZE]
                    rows = connection.execute("SELECT h.id,h.handover_date," + PROTECTED_SQL + " AS protected "
                                              "FROM handovers h WHERE h.handover_date<?" + clause +
                                              " ORDER BY h.handover_date,h.id LIMIT ?", args).fetchall()
                    if not rows:
                        break
                    # BEGIN IMMEDIATE above covers both the sending-state check
                    # and all child/parent deletes, so push/edit cannot race it.
                    ids = [row["id"] for row in rows if not row["protected"]]
                    if ids:
                        self._remove_records(connection, ids)
                    skipped = len(rows) - len(ids)
                    connection.execute("UPDATE retention_state SET last_deleted_count=last_deleted_count+?,"
                                       "last_skipped_count=last_skipped_count+? WHERE id=1", (len(ids), skipped))
                    cursor = (rows[-1]["handover_date"], rows[-1]["id"])
            deleted, skipped, message = self._finish(version, interrupted=interrupted)
            return dict(result, deleted=deleted, skipped=skipped, status="interrupted" if interrupted else "ok", message=message)
        except (sqlite3.Error, OSError, ValueError):
            # Keep database/OS error text (which may contain user data) out of UI/log receipts.
            # Finalize before releasing the leader lock, so a new run cannot be overwritten.
            try:
                if version is not None:
                    result["deleted"], result["skipped"], _ = self._finish(version, failed=True)
            except (sqlite3.Error, OSError, ValueError):
                pass
            return dict(result, status="error", message=FAILURE_MESSAGE)
