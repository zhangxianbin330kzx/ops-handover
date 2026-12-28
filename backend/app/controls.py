"""运行态告警屏蔽/静默规则台账（C1：聚焦告警屏蔽与超期解除提醒）。"""
from datetime import datetime, timedelta
from uuid import uuid4

from . import domain
from .errors import DomainError
from .integrations.duty import CST

CONTROL_KINDS = ("silence",)
CONTROL_STATUSES = ("active", "restored")
SILENCE_CATEGORIES = ("变更静默", "维护静默", "故障收敛屏蔽", "其他静默")


def _parse_dt(value):
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip().replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        try:
            dt = datetime.strptime(text[:19], "%Y-%m-%d %H:%M:%S")
        except ValueError:
            return None
    return dt.replace(tzinfo=CST) if dt.tzinfo is None else dt.astimezone(CST)


class OperationalControlsService:
    """Tracks active alert silences across shifts so expired rules are never forgotten."""

    def __init__(self, store, runtime_mode="demo"):
        self.store = store
        self.runtime_mode = runtime_mode

    def seed_demo_if_empty(self):
        if self.runtime_mode != "demo":
            return
        with self.store.connection(write=True) as connection:
            if connection.execute("SELECT COUNT(*) FROM operational_controls WHERE kind='silence'").fetchone()[0]:
                return
            now_dt = datetime.now(CST)
            stamp = now_dt.isoformat(timespec="seconds")
            overdue_ts = (now_dt - timedelta(hours=2)).strftime("%Y-%m-%d %H:%M:%S")
            upcoming_ts = (now_dt + timedelta(hours=4)).strftime("%Y-%m-%d %H:%M:%S")
            rows = [
                {
                    "kind": "silence",
                    "system_code": "PAY",
                    "target": "pay-route-gray / 灰度切流响应抖动告警",
                    "category": "变更静默",
                    "summary": "支付路由灰度发布窗口期间临时屏蔽单节点抖动告警",
                    "reason": "配合 EXAMPLE-CHANGE-008 发布窗口避免已知瞬时毛刺刷屏",
                    "impact": "核心支付成功率与大盘监控保持开启，仅静默灰度节点抖动规则",
                    "related_order_id": "EXAMPLE-CHANGE-008",
                    "operator": "张三",
                    "started_at": (now_dt - timedelta(hours=5)).strftime("%Y-%m-%d %H:%M:%S"),
                    "expected_restore_at": overdue_ts,
                },
                {
                    "kind": "silence",
                    "system_code": "AUTH",
                    "target": "auth-gateway-03 / 连接池重载瞬时告警",
                    "category": "维护静默",
                    "summary": "鉴权网关连接池调优期间临时静默单节点连接数告警",
                    "reason": "配合 EXAMPLE-CHANGE-009 维护窗口节点滚动重载",
                    "impact": "其余 5 个鉴权节点告警保持开启",
                    "related_order_id": "EXAMPLE-CHANGE-009",
                    "operator": "李四",
                    "started_at": (now_dt - timedelta(hours=1)).strftime("%Y-%m-%d %H:%M:%S"),
                    "expected_restore_at": upcoming_ts,
                },
            ]
            for item in rows:
                control_id = str(uuid4())
                connection.execute(
                    "INSERT INTO operational_controls(id,kind,status,system_code,target,category,summary,"
                    "reason,impact,related_order_id,operator,started_at,expected_restore_at,runtime_mode,"
                    "version,created_at,updated_at) VALUES(?,?,'active',?,?,?,?,?,?,?,?,?,?,?,1,?,?)",
                    (
                        control_id, item["kind"], item["system_code"], item["target"], item["category"],
                        item["summary"], item["reason"], item["impact"], item["related_order_id"],
                        item["operator"], item["started_at"], item["expected_restore_at"],
                        self.runtime_mode, stamp, stamp,
                    ),
                )

    @staticmethod
    def _decorate(row, now_dt):
        item = dict(row)
        expected = _parse_dt(item.get("expected_restore_at"))
        overdue = False
        expiring_soon = False
        if item["status"] == "active" and expected is not None:
            delta = (expected - now_dt).total_seconds()
            overdue = delta < 0
            expiring_soon = 0 <= delta <= 7200
        item["is_overdue"] = overdue
        item["is_expiring_soon"] = expiring_soon
        item["health_state"] = (
            "restored" if item["status"] == "restored"
            else "overdue" if overdue
            else "expiring" if expiring_soon
            else "active"
        )
        return item

    def list(self, *, kind=None, status=None, connection=None):
        filters = ["runtime_mode=?", "kind='silence'"]
        values = [self.runtime_mode]
        if status in CONTROL_STATUSES:
            filters.append("status=?")
            values.append(status)
        now_dt = datetime.now(CST)
        query = (
            "SELECT * FROM operational_controls WHERE " + " AND ".join(filters) +
            " ORDER BY CASE status WHEN 'active' THEN 0 ELSE 1 END, expected_restore_at ASC, created_at DESC"
        )
        if connection is not None:
            rows = connection.execute(query, values).fetchall()
        else:
            with self.store.connection() as conn:
                rows = conn.execute(query, values).fetchall()
        items = [self._decorate(row, now_dt) for row in rows]
        active = [item for item in items if item["status"] == "active"]
        return {
            "items": items,
            "summary": {
                "total": len(items),
                "active_silences": len(active),
                "overdue_silences": sum(item["is_overdue"] for item in active),
            },
            "silence_categories": list(SILENCE_CATEGORIES),
        }

    def create(self, payload):
        kind = str(payload.get("kind") or "silence").strip()
        if kind not in CONTROL_KINDS:
            raise DomainError("当前仅支持登记告警屏蔽（silence）", 422, "VALIDATION_ERROR")
        system_code = str(payload.get("system_code") or "").strip()[:100]
        target = str(payload.get("target") or "").strip()[:200]
        summary = str(payload.get("summary") or "").strip()[:1000]
        if not system_code or not summary:
            raise DomainError("所属系统与屏蔽摘要不能为空", 422, "VALIDATION_ERROR")
        category = str(payload.get("category") or "变更静默").strip()[:60]
        reason = str(payload.get("reason") or "").strip()[:2000]
        impact = str(payload.get("impact") or "").strip()[:1000]
        related_order_id = str(payload.get("related_order_id") or "").strip()[:120]
        operator = str(payload.get("operator") or "值班员").strip()[:100]
        stamp = domain.now()
        started_at = str(payload.get("started_at") or stamp.replace("T", " ")[:19]).strip()[:40]
        expected_restore_at = str(payload.get("expected_restore_at") or "").strip()[:40]
        control_id = str(uuid4())

        with self.store.connection(write=True) as connection:
            connection.execute(
                "INSERT INTO operational_controls(id,kind,status,system_code,target,category,summary,"
                "reason,impact,related_order_id,operator,started_at,expected_restore_at,runtime_mode,"
                "version,created_at,updated_at) VALUES(?,?,'active',?,?,?,?,?,?,?,?,?,?,?,1,?,?)",
                (control_id, kind, system_code, target, category, summary, reason, impact, related_order_id,
                 operator, started_at, expected_restore_at, self.runtime_mode, stamp, stamp),
            )
            self.store.audit(connection, "control.create", "control", control_id,
                             "登记告警屏蔽 [{}] {}".format(system_code, summary), actor=operator)
            row = connection.execute("SELECT * FROM operational_controls WHERE id=?", (control_id,)).fetchone()
            return self._decorate(row, datetime.now(CST))

    def restore(self, control_id, payload):
        restored_by = str(payload.get("restored_by") or "值班员").strip()[:100]
        restore_note = str(payload.get("restore_note") or "").strip()[:1000]
        stamp = domain.now()
        with self.store.connection(write=True) as connection:
            row = connection.execute("SELECT * FROM operational_controls WHERE id=? AND runtime_mode=? AND kind='silence'",
                                     (control_id, self.runtime_mode)).fetchone()
            if not row:
                raise DomainError("告警屏蔽记录不存在", 404, "NOT_FOUND")
            connection.execute(
                "UPDATE operational_controls SET status='restored',restored_at=?,restored_by=?,restore_note=?,"
                "version=version+1,updated_at=? WHERE id=?",
                (stamp, restored_by, restore_note, stamp, control_id),
            )
            self.store.audit(connection, "control.restore", "control", control_id,
                             "已解除告警屏蔽 [{}] {}".format(row["system_code"], row["summary"]),
                             actor=restored_by, metadata={"note": restore_note})
            updated = connection.execute("SELECT * FROM operational_controls WHERE id=?", (control_id,)).fetchone()
            return self._decorate(updated, datetime.now(CST))

    def delete(self, control_id, actor="值班员"):
        with self.store.connection(write=True) as connection:
            row = connection.execute("SELECT kind,system_code,summary FROM operational_controls WHERE id=? AND runtime_mode=?",
                                     (control_id, self.runtime_mode)).fetchone()
            if not row:
                raise DomainError("告警屏蔽记录不存在", 404, "NOT_FOUND")
            connection.execute("DELETE FROM operational_controls WHERE id=?", (control_id,))
            self.store.audit(connection, "control.delete", "control", control_id,
                             "删除告警屏蔽 [{}] {}".format(row["system_code"], row["summary"]), actor=actor)
            return {"deleted": control_id}
