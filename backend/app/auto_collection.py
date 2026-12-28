"""独立后台采集缓存；只有用户明确应用缓存时才更新交接记录。"""
from contextlib import contextmanager
from datetime import datetime, timedelta
import json
import re
from uuid import uuid4

from . import domain
from .errors import DomainError
from .integrations.duty import CST
from .locking import try_leader_lock
from .store import encode

POLL_SECONDS = 10
WORKER_STALE_SECONDS = 90
COLLECTION_TIMEOUT_SECONDS = 180
HEARTBEAT_KEY = "collection_worker_last_seen_at"


def timestamp(value):
    return value.isoformat(timespec="seconds")


class CollectionCancelled(Exception):
    pass


class AutoCollectionService:
    def __init__(self, service, clock=None):
        self.service, self.store = service, service.store
        self.clock = clock or (lambda: datetime.now(CST))

    @staticmethod
    def _settings(connection):
        row = connection.execute("SELECT enabled,interval_minutes,version,updated_at FROM collection_settings WHERE id=1").fetchone()
        return dict(dict(row), enabled=bool(row["enabled"])) if row else {
            "enabled": True, "interval_minutes": 15, "version": 0, "updated_at": None}

    def worker_status(self, connection):
        row = connection.execute("SELECT value FROM runtime_metadata WHERE key=?", (HEARTBEAT_KEY,)).fetchone()
        last_seen = row["value"] if row else None
        age = (self.clock() - datetime.fromisoformat(last_seen)).total_seconds() if last_seen else None
        return {"status": "unknown" if age is None else "online" if 0 <= age <= WORKER_STALE_SECONDS else "offline",
                "last_seen_at": last_seen}

    def _status_settings(self, connection):
        settings = self._settings(connection)
        state = connection.execute("SELECT * FROM collection_state WHERE id=1").fetchone()
        worker = self.worker_status(connection)
        message = state["message"] if state and state["message"] else "尚无自动采集执行记录。"
        if not settings["enabled"]:
            message = "自动采集已关闭，现有交接数据与已采集缓存保留。"
        elif state and state["run_started_at"]:
            message = ("后台正在采集，现有交接数据未更改。" if worker["status"] == "online" else
                       "上次自动采集尚未完成，当前运行状态未确认；现有交接数据未更改。")
        return dict(settings, worker=worker, next_due_at=state["next_due_at"] if state and settings["enabled"] else None,
                    last_run_at=state["last_run_at"] if state else None,
                    last_status=state["last_status"] if state else None, message=message)

    def settings(self):
        with self.store.connection() as connection:
            return self._status_settings(connection)

    def update_settings(self, body):
        now = self.clock()
        with self.store.connection(write=True) as connection:
            current = self._settings(connection)
            if current["version"] != body.expected_version:
                raise DomainError("自动采集配置已被更新，请重新读取后再保存", 409, "STALE_SETTINGS")
            state = connection.execute("SELECT last_run_at FROM collection_state WHERE id=1").fetchone()
            due = (now if not current["enabled"] or not state or not state["last_run_at"] else
                   now + timedelta(minutes=body.interval_minutes)) if body.enabled else None
            connection.execute("INSERT INTO collection_settings(id,enabled,interval_minutes,version,updated_at) VALUES(1,?,?,?,?) "
                               "ON CONFLICT(id) DO UPDATE SET enabled=excluded.enabled,interval_minutes=excluded.interval_minutes,"
                               "version=excluded.version,updated_at=excluded.updated_at",
                               (int(body.enabled), body.interval_minutes, current["version"] + 1, timestamp(now)))
            connection.execute("INSERT INTO collection_state(id,next_due_at) VALUES(1,?) "
                               "ON CONFLICT(id) DO UPDATE SET next_due_at=excluded.next_due_at",
                               (timestamp(due) if due else None,))
            return self._status_settings(connection)

    def _heartbeat(self, connection):
        connection.execute("INSERT INTO runtime_metadata(key,value) VALUES(?,?) "
                           "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (HEARTBEAT_KEY, timestamp(self.clock())))

    def heartbeat(self):
        with self.store.connection(write=True) as connection:
            self._heartbeat(connection)

    @contextmanager
    def leader_lock(self):
        database = self.store.path.resolve()
        with try_leader_lock(database.with_name(database.name + ".collection-worker.lock")) as acquired:
            yield acquired

    def _validate_snapshot(self, snapshot):
        expected = "sample" if self.service.runtime_mode == "demo" else "upstream"
        sources = snapshot["requests"] + list(snapshot["supplemental"].values())
        if (snapshot["runtime_mode"] != self.service.runtime_mode or snapshot["source"] != expected or
                not sources or any(item.get("source") != expected for item in sources)):
            raise ValueError("Collection source does not match runtime")
        datetime.fromisoformat(snapshot["fetched_at"])
        statuses = [item["status"] for item in sources]
        return "ok" if all(status == "ok" for status in statuses) else "partial" if "ok" in statuses else "error"

    def _cache(self, day, handover, snapshot, status, message):
        stamp = snapshot["fetched_at"] if snapshot is not None else timestamp(self.clock())
        with self.store.connection(write=True) as connection:
            self._heartbeat(connection)
            connection.execute("INSERT INTO collection_cache(handover_date,handover,runtime_mode,cache_id,fetched_at,status,message,source,snapshot) "
                               "VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT(handover_date,handover) DO UPDATE SET "
                               "runtime_mode=excluded.runtime_mode,cache_id=excluded.cache_id,fetched_at=excluded.fetched_at,"
                               "status=excluded.status,message=excluded.message,source=excluded.source,snapshot=excluded.snapshot",
                               (day.isoformat(), handover, self.service.runtime_mode, uuid4().hex, stamp, status, message,
                                "sample" if self.service.runtime_mode == "demo" else "upstream", encode(snapshot) if snapshot else None))

    def tick(self, should_stop=None, collect=None):
        result = {"collected": 0, "skipped": True, "status": None}
        with self.leader_lock() as leader:
            if not leader:
                return result
            now = self.clock()
            day = now.date()
            with self.store.connection(write=True) as connection:
                self._heartbeat(connection)
                connection.execute("DELETE FROM collection_cache WHERE handover_date!=?", (day.isoformat(),))
                settings = self._settings(connection)
                state = connection.execute("SELECT * FROM collection_state WHERE id=1").fetchone()
                if not settings["enabled"] or should_stop and should_stop():
                    return result
                if state and not state["run_started_at"] and state["next_due_at"] and datetime.fromisoformat(state["next_due_at"]) > now:
                    return result
                connection.execute("INSERT INTO collection_state(id,run_started_at) VALUES(1,?) "
                                   "ON CONFLICT(id) DO UPDATE SET run_started_at=excluded.run_started_at,next_due_at=NULL",
                                   (timestamp(now),))
            result["skipped"] = False
            statuses = []
            collector = collect or self.service.collect
            for handover in ("morning", "evening"):
                with self.store.connection() as connection:
                    enabled = self._settings(connection)["enabled"]
                if not enabled or self.clock().date() != day or should_stop and should_stop():
                    break
                snapshot = None
                try:
                    snapshot = collector(day, handover, "sample")
                    status = self._validate_snapshot(snapshot)
                    message = {"ok": "后台采集已完成，点击更新后才会替换交接数据。",
                               "partial": "后台采集部分成功，应用后仍需核实未成功的数据来源。",
                               "error": "本轮后台采集失败，现有交接数据未更改。"}[status]
                    if status == "error":
                        snapshot = None
                except CollectionCancelled:
                    break
                except TimeoutError:
                    status, message, snapshot = "error", "后台采集超时，现有交接数据未更改。", None
                except Exception:
                    status, message, snapshot = "error", "后台采集失败或数据结构无效，现有交接数据未更改。", None
                if self.clock().date() != day or should_stop and should_stop():
                    break
                self._cache(day, handover, snapshot, status, message)
                statuses.append(status)
                result["collected"] += 1
            completed = self.clock()
            status = ("ok" if statuses == ["ok", "ok"] else "error" if not statuses or all(item == "error" for item in statuses)
                      else "partial")
            with self.store.connection(write=True) as connection:
                self._heartbeat(connection)
                settings = self._settings(connection)
                interrupted = len(statuses) != 2
                due = (completed if interrupted else completed + timedelta(minutes=settings["interval_minutes"])) if settings["enabled"] else None
                connection.execute("UPDATE collection_state SET run_started_at=NULL,last_run_at=?,last_status=?,next_due_at=?,message=? WHERE id=1",
                                   (timestamp(completed), status, timestamp(due) if due else None,
                                    "本轮后台采集{}，现有交接数据未更改。".format("成功" if status == "ok" else "部分成功" if status == "partial" else "未完成或失败")))
                connection.execute("DELETE FROM collection_cache WHERE handover_date!=?", (completed.date().isoformat(),))
            result["status"] = status
            return result

    def _applicable(self, connection, record):
        if not record.get("is_current") or record["handover_date"] != self.clock().date().isoformat() or record["phase"] not in ("DRAFT", "REJECTED"):
            return False
        if connection.execute("SELECT 1 FROM deliveries WHERE handover_id=? AND status='sending'", (record["id"],)).fetchone():
            return False
        deliveries = connection.execute("SELECT task_id,kind,status,stage FROM deliveries WHERE handover_id=? AND revision=?",
                                        (record["id"], record["revision"])).fetchall()
        if record["phase"] == "DRAFT":
            return not deliveries
        for delivery in deliveries:
            if delivery["task_id"] == domain.task_id(record, "notice") or delivery["status"] != "success":
                return False
            previous = re.fullmatch(r"handover-([0-9]+)", delivery["stage"]) if delivery["kind"] in ("brief", "notice") else (
                re.fullmatch(r"reminder-([0-9]+)-[0-9]+", delivery["stage"]) if delivery["kind"] == "reminder" else None)
            if previous is None or int(previous.group(1)) > record["round"]:
                return False
        return True

    def _newer(self, row, record):
        return (row is not None and row["runtime_mode"] == self.service.runtime_mode and
                row["status"] in ("ok", "partial") and row["snapshot"] is not None and
                datetime.fromisoformat(row["fetched_at"]) > datetime.fromisoformat(record["snapshot"]["fetched_at"]))

    def status(self, handover_id):
        with self.store.connection() as connection:
            record = self.service.read_record(connection, handover_id)
            row = connection.execute("SELECT * FROM collection_cache WHERE handover_date=? AND handover=? AND runtime_mode=?",
                                     (record["handover_date"], record["handover"], self.service.runtime_mode)).fetchone()
            available = bool(record.get("is_current") and record["handover_date"] == self.clock().date().isoformat()
                             and self._newer(row, record))
            return {"available": available, "cache_id": row["cache_id"] if row else None,
                    "fetched_at": row["fetched_at"] if row else None, "status": row["status"] if row else None,
                    "message": row["message"] if row else "尚无后台采集缓存，现有交接数据未更改。",
                    "source": row["source"] if row else None, "can_apply": bool(available and self._applicable(connection, record))}

    def apply(self, handover_id, body, *, compact=False):
        with self.store.connection(write=True) as connection:
            record = self.service.read_record(connection, handover_id)
            self.store.check_version(record, body.expected_version)
            if not self._applicable(connection, record):
                raise DomainError("当前交接已冻结、不是今天的本次交接，或已建立推送任务，不能应用后台缓存", 409, "COLLECTION_NOT_APPLICABLE")
            row = connection.execute("SELECT * FROM collection_cache WHERE handover_date=? AND handover=?",
                                     (record["handover_date"], record["handover"])).fetchone()
            if row is None or row["cache_id"] != body.cache_id:
                raise DomainError("后台采集缓存已更新或过期，请重新查看后再确认更新", 409, "STALE_COLLECTION_CACHE")
            if not self._newer(row, record):
                raise DomainError("该缓存不可用或不比当前快照更新，现有交接数据未更改", 409, "COLLECTION_UNAVAILABLE")
            snapshot = json.loads(row["snapshot"])
            try:
                self._validate_snapshot(snapshot)
            except (KeyError, TypeError, ValueError):
                raise DomainError("后台缓存的数据来源或结构不匹配，请等待下一次采集", 409, "COLLECTION_UNAVAILABLE")
            self.service._replace_snapshot(connection, record, snapshot, "sample", "采用后台采集")
        return self.service.get(handover_id, summary=compact)
