"""持久化未确认提醒；扫描与发送由独立 worker 执行，不依赖页面计时。"""
from datetime import datetime, timedelta
import hashlib
import json

from . import domain
from .errors import DeliveryRejected, DomainError
from .integrations.duty import CST
from .models import MISSING
from .store import encode

POLL_SECONDS = 10
CLAIM_SECONDS = 120
WORKER_STALE_SECONDS = 90
HEARTBEAT_KEY = "reminder_worker_last_seen_at"


def timestamp(value):
    return value.isoformat(timespec="seconds")


class ReminderService:
    def __init__(self, service, clock=None):
        self.service = service
        self.store = service.store
        self.clock = clock or (lambda: datetime.now(CST))

    def worker_status(self, connection):
        row = connection.execute("SELECT value FROM runtime_metadata WHERE key=?", (HEARTBEAT_KEY,)).fetchone()
        last_seen = row["value"] if row else None
        status = "not_started"
        if last_seen:
            age = (self.clock() - datetime.fromisoformat(last_seen)).total_seconds()
            status = "running" if 0 <= age <= WORKER_STALE_SECONDS else "stale"
        return {"status": status, "last_seen_at": last_seen}

    @staticmethod
    def _settings(connection):
        row = connection.execute(
            "SELECT enabled,interval_minutes,version,updated_at,escalation_contact,max_reminders,stop_after_hours "
            "FROM reminder_settings WHERE id=1"
        ).fetchone()
        if not row:
            return {"enabled": True, "interval_minutes": 15, "version": 0, "updated_at": None,
                    "escalation_contact": None, "max_reminders": 8, "stop_after_hours": 12}
        return {**dict(row), "enabled": bool(row["enabled"]),
                "max_reminders": row["max_reminders"] if row["max_reminders"] is not None else 8,
                "stop_after_hours": row["stop_after_hours"] if row["stop_after_hours"] is not None else 12,
                "escalation_contact": json.loads(row["escalation_contact"]) if row["escalation_contact"] else None}

    def settings(self):
        with self.store.connection() as connection:
            return {**self._settings(connection), "worker": self.worker_status(connection)}

    def update_settings(self, body):
        current_time = self.clock()
        with self.store.connection(write=True) as connection:
            current = self._settings(connection)
            if current["version"] != body.expected_version:
                raise DomainError("提醒配置已被更新，请重新读取后再保存", 409, "STALE_SETTINGS")
            contact = current["escalation_contact"] if body.escalation_contact is MISSING else body.escalation_contact
            max_reminders = current["max_reminders"] if getattr(body, "max_reminders", MISSING) is MISSING else body.max_reminders
            stop_after_hours = current["stop_after_hours"] if getattr(body, "stop_after_hours", MISSING) is MISSING else body.stop_after_hours
            connection.execute(
                "INSERT INTO reminder_settings(id,enabled,interval_minutes,version,updated_at,escalation_contact,max_reminders,stop_after_hours) VALUES(1,?,?,?,?,?,?,?) "
                "ON CONFLICT(id) DO UPDATE SET enabled=excluded.enabled,interval_minutes=excluded.interval_minutes,"
                "version=excluded.version,updated_at=excluded.updated_at,escalation_contact=excluded.escalation_contact,"
                "max_reminders=excluded.max_reminders,stop_after_hours=excluded.stop_after_hours",
                (int(body.enabled), body.interval_minutes, current["version"] + 1, timestamp(current_time),
                 encode(contact) if contact else None, max_reminders, stop_after_hours))
            # 只改联系人不影响已排定的时间和次数；已认领任务保留认领时的通知对象。
            if (current["enabled"], current["interval_minutes"]) != (body.enabled, body.interval_minutes):
                next_due = timestamp(current_time + timedelta(minutes=body.interval_minutes)) if body.enabled else None
                connection.execute("UPDATE reminder_schedules SET next_due_at=?,updated_at=? WHERE state='waiting'",
                                   (next_due, timestamp(current_time)))
            return {**self._settings(connection), "worker": self.worker_status(connection)}

    def start(self, connection, record):
        """仅在本轮两种交班推送成功的事务中创建；不回填升级前的历史待确认。"""
        notice = connection.execute("SELECT group_id FROM deliveries WHERE task_id=? AND status='success'",
                                    (domain.task_id(record, "notice"),)).fetchone()
        settings = self._settings(connection)
        current_time = self.clock()
        recipients = [{"mobilePhone": person.get("mobilePhone")} for person in domain.notification_recipients(record)]
        next_due = timestamp(current_time + timedelta(minutes=settings["interval_minutes"])) if settings["enabled"] else None
        connection.execute(
            "INSERT OR IGNORE INTO reminder_schedules(handover_id,revision,round,state,started_at,next_due_at,group_id,recipients,updated_at) "
            "VALUES(?,?,?,'waiting',?,?,?,?,?)",
            (record["id"], record["revision"], record["round"], timestamp(current_time), next_due,
             notice["group_id"], encode(recipients), timestamp(current_time)))

    def stop(self, connection, record):
        connection.execute("UPDATE reminder_schedules SET state='stopped',next_due_at=NULL,updated_at=? "
                           "WHERE handover_id=? AND state!='stopped'",
                           (timestamp(self.clock()), record["id"]))

    def status(self, handover_id):
        with self.store.connection() as connection:
            record = self.service.read_record(connection, handover_id)
            return self.status_for_record(connection, record)

    def status_for_record(self, connection, record):
        settings = self._settings(connection)
        row = connection.execute("SELECT * FROM reminder_schedules WHERE handover_id=? AND revision=? AND round=?",
                                 (record["id"], record["revision"], record["round"])).fetchone()
        state, error, next_due = "not_scheduled", None, None
        if row:
            state, error = row["state"], row["error"]
            if record["phase"] != "PENDING_CONFIRM":
                state = "stopped"
            elif state == "sending":
                if row["claim_until"] <= timestamp(self.clock()):
                    state, error = "blocked", "上次提醒处理中断或超时，结果待核实，已停止后续提醒。"
                else:
                    state = "waiting"
            elif state == "waiting":
                state = "waiting" if settings["enabled"] else "disabled"
                next_due = row["next_due_at"] if settings["enabled"] else None
        return {"state": state, "interval_minutes": settings["interval_minutes"], "next_due_at": next_due,
                "sent_count": row["sent_count"] if row else 0, "last_sent_at": row["last_sent_at"] if row else None,
                "max_reminders": settings["max_reminders"], "stop_after_hours": settings["stop_after_hours"],
                "escalation_contact_name": settings["escalation_contact"]["name"] if settings["escalation_contact"] else None,
                "error": error, "worker": self.worker_status(connection)}

    def resume(self, handover_id, expected_version, note="", actor="值班员"):
        """Manually resume a blocked reminder schedule after external verification (F2)."""
        current_time = self.clock()
        with self.store.connection(write=True) as connection:
            record = self.service.mutable(connection, handover_id, expected_version, ("PENDING_CONFIRM",))
            row = connection.execute(
                "SELECT * FROM reminder_schedules WHERE handover_id=? AND revision=? AND round=?",
                (record["id"], record["revision"], record["round"]),
            ).fetchone()
            if not row or row["state"] != "blocked":
                raise DomainError("当前提醒未处于阻塞状态，无需手动恢复", 409, "REMINDER_NOT_BLOCKED")
            settings = self._settings(connection)
            next_due = timestamp(current_time + timedelta(minutes=settings["interval_minutes"])) if settings["enabled"] else None
            connection.execute(
                "UPDATE reminder_schedules SET state='waiting',next_due_at=?,claim_until=NULL,error=NULL,updated_at=? "
                "WHERE handover_id=? AND revision=? AND round=?",
                (next_due, timestamp(current_time), record["id"], record["revision"], record["round"]),
            )
            msg = "人工核实提醒结果后已恢复后续提醒。" + (("说明：" + note.strip()) if note and note.strip() else "")
            self.store.save(connection, record, msg)
            self.store.audit(connection, "reminder.resume", "handover", record["id"], msg, actor=actor)
        return self.status(handover_id)

    def recover_expired(self, connection):
        """只回收提醒自身的租约；绝不重发，也不处理手动图片/通知任务。"""
        now = timestamp(self.clock())
        rows = connection.execute("SELECT * FROM reminder_schedules WHERE state='sending' AND claim_until<=?", (now,)).fetchall()
        for row in rows:
            error = "上次提醒处理中断或超时，结果待核实，已停止后续提醒。"
            changed = connection.execute("UPDATE deliveries SET status='unknown',error=?,updated_at=? "
                                         "WHERE task_id=? AND kind='reminder' AND status='sending'",
                                         (error, now, row["task_id"])).rowcount
            if changed:
                connection.execute("UPDATE reminder_schedules SET state='blocked',next_due_at=NULL,error=?,updated_at=? "
                                   "WHERE handover_id=? AND revision=? AND round=? AND state='sending' AND task_id=?",
                                   (error, now, row["handover_id"], row["revision"], row["round"], row["task_id"]))
                connection.execute("INSERT INTO events(handover_id,at,message) VALUES(?,?,?)",
                                   (row["handover_id"], now, error))

    @staticmethod
    def message(record, number, started_at, now):
        outgoing = domain.role_person(record, "outgoing")
        incoming = domain.role_person(record, "incoming")
        waited = max(0, int((now - datetime.fromisoformat(started_at)).total_seconds() // 60))
        lines = ["【OPS运维团队交接待确认提醒】", domain.notice_date_line(record),
                 "👤 交班人：" + outgoing["name"], "👤 接班人：" + incoming["name"],
                 "⏳ 已等待 {} 分钟，接班尚未确认。".format(waited),
                 "🔔 第 {} 次自动提醒".format(number)]
        return "\n".join(lines + ["👉 请接班人进入交接平台完成核对并确认接班。"])

    def _claim(self, handover_id, revision, round_number):
        now = self.clock()
        with self.store.connection(write=True) as connection:
            settings = self._settings(connection)
            row = connection.execute("SELECT * FROM reminder_schedules WHERE handover_id=? AND revision=? AND round=?",
                                     (handover_id, revision, round_number)).fetchone()
            if not settings["enabled"] or not row or row["state"] != "waiting" or not row["next_due_at"] or row["next_due_at"] > timestamp(now):
                return None
            record = self.service.read_record(connection, handover_id)
            if record["phase"] != "PENDING_CONFIRM" or (record["revision"], record["round"]) != (revision, round_number):
                connection.execute("UPDATE reminder_schedules SET state='stopped',next_due_at=NULL,updated_at=? "
                                   "WHERE handover_id=? AND revision=? AND round=?",
                                   (timestamp(now), handover_id, revision, round_number))
                return None
            # Guardrail: stop reminding once max_reminders or stop_after_hours is reached (F2).
            age_hours = (now - datetime.fromisoformat(row["started_at"])).total_seconds() / 3600.0
            if (row["sent_count"] >= settings["max_reminders"]) or (age_hours >= settings["stop_after_hours"]):
                reason = "已达到自动提醒上限（{} 次 / {} 小时），提醒已自动停止，请人工确认交接。".format(
                    settings["max_reminders"], settings["stop_after_hours"]
                )
                connection.execute("UPDATE reminder_schedules SET state='expired',next_due_at=NULL,error=?,updated_at=? "
                                   "WHERE handover_id=? AND revision=? AND round=?",
                                   (reason, timestamp(now), handover_id, revision, round_number))
                connection.execute("INSERT INTO events(handover_id,at,message) VALUES(?,?,?)",
                                   (handover_id, timestamp(now), reason))
                return None
            if connection.execute("SELECT 1 FROM deliveries WHERE handover_id=? AND status='sending'", (handover_id,)).fetchone():
                return None
            number = row["attempt_number"] + 1
            task_id = "{}:v{}:reminder:{}:{}".format(handover_id, revision, round_number, number)
            contact = settings["escalation_contact"] if number >= 2 else None
            recipients = json.loads(row["recipients"])
            if contact and not any((person.get("mobilePhone") or "").strip() == contact["mobilePhone"] for person in recipients):
                recipients.append({"mobilePhone": contact["mobilePhone"]})
            content = self.message(record, number, row["started_at"], now)
            connection.execute("INSERT INTO deliveries(task_id,handover_id,revision,stage,kind,status,content,content_hash,attempts,group_id,created_at,updated_at) "
                               "VALUES(?,?,?,?,'reminder','sending',?,?,1,?,?,?)",
                               (task_id, handover_id, revision, "reminder-{}-{}".format(round_number, number), content,
                                hashlib.sha256(content.encode("utf-8")).hexdigest(), row["group_id"], timestamp(now), timestamp(now)))
            connection.execute("UPDATE reminder_schedules SET state='sending',next_due_at=NULL,attempt_number=?,task_id=?,claim_until=?,error=NULL,updated_at=? "
                               "WHERE handover_id=? AND revision=? AND round=?",
                               (number, task_id, timestamp(now + timedelta(seconds=CLAIM_SECONDS)), timestamp(now), handover_id, revision, round_number))
            connection.execute("UPDATE runtime_metadata SET value=? WHERE key=?", (timestamp(now), HEARTBEAT_KEY))
            return {**dict(row), "task_id": task_id, "content": content, "attempt_number": number, "recipients": encode(recipients)}

    def _deliver(self, task):
        with self.store.connection() as connection:
            claimed = connection.execute("SELECT state,task_id,claim_until FROM reminder_schedules "
                                         "WHERE handover_id=? AND revision=? AND round=?",
                                         (task["handover_id"], task["revision"], task["round"])).fetchone()
            if not claimed or claimed["state"] != "sending" or claimed["task_id"] != task["task_id"] or claimed["claim_until"] <= timestamp(self.clock()):
                return "blocked"
        receipt, error, status = None, None, "success"
        try:
            receipt = self.service.messenger.send_text(task["content"], task_id=task["task_id"],
                                                       recipients=json.loads(task["recipients"]), group_id=task["group_id"])
            if not isinstance(receipt, dict) or receipt.get("status") not in ("sent", "simulated") or not receipt.get("receipt_id"):
                raise RuntimeError("invalid reminder receipt")
            if self.service.runtime_mode == "production" and receipt["status"] != "sent":
                raise RuntimeError("production reminder receipt must be verified")
            encode(receipt).encode("utf-8")
        except DeliveryRejected as failure:
            status, error = "failed", str(failure)
        except Exception:
            status, error = "unknown", "提醒发送结果未知，请核实外部结果；已停止本轮后续提醒。"
        completed = self.clock()
        with self.store.connection(write=True) as connection:
            connection.execute("UPDATE runtime_metadata SET value=? WHERE key=?", (timestamp(completed), HEARTBEAT_KEY))
            delivery = connection.execute("SELECT status FROM deliveries WHERE task_id=?", (task["task_id"],)).fetchone()
            # 过期租约已标为未知时，迟到的执行者不得重新启动提醒计划。
            if not delivery or delivery["status"] != "sending":
                return "blocked"
            record = self.service.read_record(connection, task["handover_id"])
            active = record["phase"] == "PENDING_CONFIRM" and (record["revision"], record["round"]) == (task["revision"], task["round"])
            settings = self._settings(connection)
            next_due = timestamp(completed + timedelta(minutes=settings["interval_minutes"])) if status == "success" and active and settings["enabled"] else None
            state = ("waiting" if status == "success" else "blocked") if active else "stopped"
            connection.execute("UPDATE deliveries SET status=?,receipt=?,error=?,updated_at=? WHERE task_id=?",
                               (status, encode(receipt) if status == "success" else None, error, timestamp(completed), task["task_id"]))
            connection.execute("UPDATE reminder_schedules SET state=?,next_due_at=?,sent_count=sent_count+?,last_sent_at=CASE WHEN ? THEN ? ELSE last_sent_at END,"
                               "claim_until=NULL,error=?,updated_at=? WHERE handover_id=? AND revision=? AND round=? AND task_id=?",
                               (state, next_due, int(status == "success"), int(status == "success"), timestamp(completed), error, timestamp(completed),
                                task["handover_id"], task["revision"], task["round"], task["task_id"]))
            message = "第 {} 轮第 {} 次未确认提醒".format(task["round"], task["attempt_number"])
            message += ("模拟推送成功。" if receipt.get("status") == "simulated" else "推送成功。") if status == "success" else "未完成；" + error
            connection.execute("INSERT INTO events(handover_id,at,message) VALUES(?,?,?)", (task["handover_id"], timestamp(completed), message))
        return "sent" if status == "success" else "blocked"

    def tick(self, limit=50, should_stop=None):
        """每轮只取当前到期计划，不补发停机期间的多个时间点。"""
        with self.store.connection(write=True) as connection:
            now = timestamp(self.clock())
            connection.execute("INSERT INTO runtime_metadata(key,value) VALUES(?,?) "
                               "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (HEARTBEAT_KEY, now))
            self.recover_expired(connection)
            self.store.recover_interrupted_pushes(connection)
            due = connection.execute("SELECT handover_id,revision,round FROM reminder_schedules "
                                     "WHERE state='waiting' AND next_due_at<=? ORDER BY next_due_at LIMIT ?", (now, limit)).fetchall()
        result = {"sent": 0, "blocked": 0}
        for row in due:
            if should_stop and should_stop():
                break
            task = self._claim(row["handover_id"], row["revision"], row["round"])
            if task:
                result[self._deliver(task)] += 1
        return result
