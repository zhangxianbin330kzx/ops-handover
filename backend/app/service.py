"""OPS 值班交接核心服务编排（V5.2：台账联动、双班变更步骤追踪、单模块重试、原因继承、管控台账、退回闭环与高速列表）。"""
from contextlib import ExitStack
import base64
from datetime import date, datetime, timedelta
import hashlib
import json
import re
import struct
from uuid import NAMESPACE_URL, uuid4, uuid5

from . import copilot, domain
from .ai_settings import AiSettingsService
from .analytics import AnalyticsService
from .auto_collection import AutoCollectionService
from .change_tracking import (
    CORE_CHANGE_SYSTEMS,
    ChangeTrackingService,
    enrich_change_row,
    matches_impact_filter,
    summarize_change_board,
)
from .changes import execution_mode as change_execution_mode
from .controls import OperationalControlsService
from .errors import DeliveryRejected, DomainError
from .integrations.collection import (
    GROUPS as CHANGE_GROUPS,
    collect_single_source,
    collect_snapshot,
    keys_for,
)
from .integrations.duty import CST, member_key
from .integrations.handover_info import compact_info, filter_maintenance
from .integrations.supplemental import collect_single_supplemental, collect_supplemental, effective_supplemental
from .issues import IssueLedgerService
from .models import CreateHandover
from .reason_validation import reason_error
from .reminders import ReminderService
from .retention import HistoryRetentionService
from .store import encode

NOTICE_LOCK_REASON = "本阶段消息已建立推送任务，正文已锁定，不能再编辑或恢复；请查看推送回执。"


def _exception_business_keys(record):
    """Map stable business keys to exception item IDs for smart carry-over across recollects (D1)."""
    snapshot = record["snapshot"]
    keys = {}
    insp_iter = iter(snapshot.get("raw", {}).get("inspection") or [])
    alert_iter = iter(snapshot.get("raw", {}).get("alerts") or [])
    for item in snapshot.get("items", []):
        key, item_id = item["key"], item["id"]
        if item_id.endswith("-empty") or key not in ("inspection", "alerts"):
            continue
        if key == "inspection":
            row = next(insp_iter, {})
            bkey = ("inspection", str(row.get("system") or "").strip(), str(row.get("rule_name") or "").strip())
            if bkey[1] or bkey[2]:
                keys.setdefault(bkey, []).append(item_id)
        elif key == "alerts":
            row = next(alert_iter, {})
            if str(row.get("status") or "").strip() in ("已关闭", "已完成"):
                continue
            alert_key = str(row.get("alertKey") or "").strip()
            if alert_key:
                keys.setdefault(("alerts", alert_key), []).append(item_id)
    for ex in domain.exception_items(record):
        if ex["group"] == "batch":
            bkey = ("batch", ex.get("system") or "", ex.get("region") or "")
            keys.setdefault(bkey, []).append(ex["id"])
    return keys


def _inherit_exception_reasons(old_record, new_record):
    """Carry over non-empty reasons from old_record to matching items in new_record."""
    old_reasons = old_record.get("exception_reasons") or {}
    if not old_reasons:
        return {}, []
    old_keys = _exception_business_keys(old_record)
    new_keys = _exception_business_keys(new_record)
    inherited = {}
    inherited_ids = []
    for bkey, new_ids in new_keys.items():
        old_ids = old_keys.get(bkey) or []
        for idx, new_id in enumerate(new_ids):
            source_id = old_ids[idx] if idx < len(old_ids) else (old_ids[0] if old_ids else None)
            if source_id and old_reasons.get(source_id, "").strip():
                inherited[new_id] = old_reasons[source_id]
                inherited_ids.append(new_id)
    return inherited, inherited_ids


class HandoverService:
    def __init__(self, store, collector, duty_provider, messenger, *, test_tools_enabled=False,
                 default_group_id="", group_source=None, runtime_mode="demo"):
        self.store, self.collector, self.duty_provider, self.messenger = store, collector, duty_provider, messenger
        self.runtime_mode = runtime_mode
        self.test_tools_enabled = test_tools_enabled and runtime_mode == "demo"
        self.default_group_id = default_group_id or messenger.group_id
        self.group_source = group_source or ("default" if self.default_group_id else "unconfigured")
        self.reminders = ReminderService(self)
        self.auto_collection = AutoCollectionService(self)
        self.retention = HistoryRetentionService(self)
        self.issues = IssueLedgerService(store, runtime_mode=runtime_mode)
        self.change_tracking = ChangeTrackingService(store)
        self.controls = OperationalControlsService(store, runtime_mode=runtime_mode)
        self.ai_settings = AiSettingsService(store)
        self.analytics = AnalyticsService(self)

    def _push_settings(self, connection):
        saved = connection.execute("SELECT group_id,version,updated_at FROM push_settings WHERE id=1").fetchone()
        settings = {**dict(saved), "source": "saved"} if saved else {
            "group_id": self.default_group_id, "version": 0, "updated_at": None, "source": self.group_source,
        }
        return {**settings, "push_mode": self.messenger.mode_for_group(settings["group_id"])}

    def push_settings(self):
        with self.store.connection() as connection:
            return self._push_settings(connection)

    def update_push_settings(self, body):
        with self.store.connection(write=True) as connection:
            current = self._push_settings(connection)
            if body.expected_version != current["version"]:
                raise DomainError("推送配置已被更新，请重新读取后再保存", 409, "STALE_SETTINGS")
            connection.execute(
                "INSERT INTO push_settings(id,group_id,version,updated_at) VALUES(1,?,?,?) "
                "ON CONFLICT(id) DO UPDATE SET group_id=excluded.group_id,version=excluded.version,updated_at=excluded.updated_at",
                (body.group_id, current["version"] + 1, domain.now()))
            self.store.audit(connection, "settings.push", "settings", "push", "更新默认推送群配置")
            return self._push_settings(connection)

    def require_scenario(self, scenario):
        if scenario != "sample" and not self.test_tools_enabled:
            raise DomainError("仅测试环境允许使用联调模拟场景", 403, "TEST_TOOLS_DISABLED")

    def require_runtime(self, record):
        snapshot = record["snapshot"]
        mode = record.get("runtime_mode", "demo")
        snapshot_mode = snapshot.get("runtime_mode", "demo")
        sample_source = snapshot.get("source") == "sample" or any(
            item.get("source") == "sample" for item in snapshot.get("requests", [])) or any(
            item.get("source") == "sample" for item in snapshot.get("supplemental", {}).values())
        if mode != self.runtime_mode or snapshot_mode != self.runtime_mode or self.runtime_mode == "production" and sample_source:
            raise DomainError("交接记录或快照所属运行模式与当前服务不一致，不能复用", 409, "RUNTIME_MODE_MISMATCH")
        snapshot["supplemental"] = effective_supplemental(snapshot, record["handover"])
        record["runtime_mode"] = mode
        snapshot["runtime_mode"] = snapshot_mode
        record.setdefault("collection_exceptions", {})
        record.setdefault("inherited_reason_ids", [])
        return record

    def read_record(self, connection, handover_id):
        return self.require_runtime(self.store.get(connection, handover_id))

    @staticmethod
    def decorate_delivery(item):
        item["receipt"] = json.loads(item["receipt"]) if item["receipt"] else None
        receipt = item["receipt"]
        if not item["group_id"] and item["status"] == "success" and receipt and receipt.get("status") in ("sent", "simulated", "manual_verified"):
            target = receipt.get("group_id")
            if isinstance(target, str) and target.strip():
                item["group_id"] = target
        return item

    def _enriched_changes(self, connection, record):
        raw_changes = domain.rows(record["snapshot"], "changes")
        if not raw_changes:
            return []
        overrides = self.change_tracking.overrides_map(connection)
        alerts = record["snapshot"].get("raw", {}).get("alerts") or []
        events_mod = record["snapshot"].get("supplemental", {}).get("alert_events") or {}
        alert_events = events_mod.get("data") if events_mod.get("status") == "ok" else []
        rights_mod = record["snapshot"].get("supplemental", {}).get("rights") or {}
        rights_data = rights_mod.get("data") if rights_mod.get("status") == "ok" else None
        now_dt = datetime.now(CST)
        return [
            enrich_change_row(
                row,
                overrides.get(row.get("orderId")),
                now_dt=now_dt,
                alerts=alerts,
                alert_events=alert_events,
                rights_data=rights_data,
            )
            for row in raw_changes
        ]

    def _attach_notice_context(self, connection, record):
        enriched_changes = self._enriched_changes(connection, record)
        record["change_board"] = summarize_change_board(enriched_changes)
        controls_bundle = self.controls.list(connection=connection)
        record["operational_controls"] = controls_bundle["summary"]
        record["operational_control_items"] = [item for item in controls_bundle["items"] if item["status"] == "active"][:8]

    def get(self, handover_id, *, summary=False):
        with self.store.connection() as connection:
            connection.execute("BEGIN")
            record = self.read_record(connection, handover_id)
            record["reminder"] = self.reminders.status_for_record(connection, record)
            enriched_changes = self._enriched_changes(connection, record)
            record["change_board"] = summarize_change_board(enriched_changes)
            if not summary:
                record["events"] = [dict(row) for row in connection.execute("SELECT id,at,message FROM events WHERE handover_id=? ORDER BY id", (handover_id,))]
            delivery_query = "SELECT task_id,revision,stage,kind,status,attempts,receipt,error,group_id,created_at,updated_at FROM deliveries WHERE handover_id=?"
            delivery_args = (handover_id,)
            if summary:
                delivery_query += " AND task_id IN (?,?)"
                delivery_args += (domain.task_id(record, "brief"), domain.task_id(record, "notice"))
            history = [self.decorate_delivery(dict(row)) for row in connection.execute(delivery_query + " ORDER BY rowid", delivery_args)]
            if not summary:
                record["delivery_history"] = history
            record["deliveries"] = {kind: next((item for item in history if item["task_id"] == domain.task_id(record, kind)), None) for kind in ("brief", "notice")}
            notice_delivery = connection.execute("SELECT content FROM deliveries WHERE task_id=?", (domain.task_id(record, "notice"),)).fetchone()
            sending = any(item["status"] == "sending" for item in history)
            push_mode = self._push_settings(connection)["push_mode"]
            record["versions"] = [dict(row) for row in connection.execute("SELECT revision,created_at FROM snapshots WHERE handover_id=? ORDER BY revision DESC", (handover_id,))]
            if summary:
                record["round_history"] = []
                for row in connection.execute("SELECT body FROM round_history WHERE handover_id=? ORDER BY round DESC", (handover_id,)):
                    archived = self.require_runtime(json.loads(row["body"]))
                    record["round_history"].append({**{key: archived[key] for key in ("round", "revision", "archived_at", "phase", "archive_reason")},
                                                   "runtime_mode": archived["runtime_mode"], "phase_label": domain.PHASES[archived["phase"]], **domain.check_counts(archived)})
            else:
                record["round_history"] = [self.decorate_round(json.loads(row["body"])) for row in connection.execute(
                    "SELECT body FROM round_history WHERE handover_id=? ORDER BY round DESC", (handover_id,))]

        controls_bundle = self.controls.list()
        record["operational_controls"] = controls_bundle["summary"]
        record["operational_control_items"] = [item for item in controls_bundle["items"] if item["status"] == "active"][:8]

        if not summary:
            record["items"] = domain.confirmation_items(record)
        record["exception_items"] = domain.exception_items(record)
        record["collection_gaps"] = domain.collection_gaps(record)
        record["exception_gate_active"] = domain.exception_gate_active(record)
        record["people"] = {role: domain.role_person(record, role) for role in ("outgoing", "incoming")}
        context = domain.notice_context(record)
        generated = domain.notice(record, push_mode)
        reason = (NOTICE_LOCK_REASON if notice_delivery else
                  "有推送正在处理中，暂不能修改消息。" if sending else
                  "当前环境不允许修改联调模拟记录。" if record["scenario"] != "sample" and not self.test_tools_enabled else "")
        preview = domain.edited_notice(record, push_mode) if context in record.get("notice_edits", {}) else generated
        record.update(notice=notice_delivery["content"] if notice_delivery else preview,
                      notice_generated=generated, notice_context=context, notice_customized=context in record.get("notice_edits", {}),
                      notice_editable=not bool(reason), notice_lock_reason=reason)
        record["phase_label"] = domain.PHASES[record["phase"]]
        record["push_mode"] = push_mode
        record["change_groups"] = domain.snapshot_groups(record["snapshot"])
        record.setdefault("brief_item_ids", [])
        record.setdefault("is_current", False)
        record.setdefault("inherited_reason_ids", [])
        record.pop("notice_edits", None)
        if summary:
            record["summary"] = domain.item_summary(record)
            record.pop("exception_reasons", None)
            record["snapshot"] = {key: record["snapshot"][key] for key in ("duty", "requests", "fetched_at", "source", "runtime_mode", "supplemental")}
            record["snapshot"]["supplemental"] = compact_info(record["snapshot"]["supplemental"])
        return record

    def decorate_round(self, record):
        self.require_runtime(record)
        record["change_groups"] = domain.snapshot_groups(record["snapshot"])
        record["exception_items"] = domain.exception_items(record)
        record["collection_gaps"] = domain.collection_gaps(record)
        record["items"] = domain.confirmation_items(record)
        record["people"] = {role: domain.role_person(record, role) for role in ("outgoing", "incoming")}
        record["phase_label"] = domain.PHASES[record["phase"]]
        record.setdefault("brief_item_ids", [])
        record.pop("notice_edits", None)
        return record

    def archived_round(self, handover_id, round_number):
        with self.store.connection() as connection:
            self.read_record(connection, handover_id)
            row = connection.execute("SELECT body FROM round_history WHERE handover_id=? AND round=?", (handover_id, round_number)).fetchone()
            if not row:
                raise DomainError("该轮交接归档不存在", 404, "NOT_FOUND")
            return self.decorate_round(json.loads(row["body"]))

    def activity(self, handover_id):
        with self.store.connection() as connection:
            connection.execute("BEGIN")
            self.read_record(connection, handover_id)
            events = [dict(row) for row in connection.execute(
                "SELECT id,at,message FROM events WHERE handover_id=? ORDER BY id", (handover_id,))]
            deliveries = [dict(row) for row in connection.execute(
                "SELECT task_id,revision,stage,kind,status,attempts,receipt,error,group_id,created_at,updated_at "
                "FROM deliveries WHERE handover_id=? ORDER BY rowid", (handover_id,))]
        for delivery in deliveries:
            self.decorate_delivery(delivery)
        return {"events": events, "delivery_history": deliveries}

    @staticmethod
    def progress(record, items=None):
        summary = domain.item_summary(record, items)
        return {"total": summary["total"], "checked": summary["checked"], "annotated": summary["annotated"],
                "groups": {key: {"total": value["total"], "checked": value["checked"]} for key, value in summary["groups"].items()}}

    def items(self, handover_id, revision, group, page, page_size, q, system, status, level, check_state, sort,
              change_group="", execution_mode="", execution_bucket="", core_system="", order_category="", impact_filter=""):
        with self.store.connection() as connection:
            record = self.read_record(connection, handover_id)
            if record["revision"] != revision:
                raise DomainError("采集快照已更新，请刷新列表后重试", 409, "STALE_REVISION")
            overrides = self.change_tracking.overrides_map(connection)

        items = domain.listed_items(record)
        alerts_raw = record["snapshot"].get("raw", {}).get("alerts") or []
        events_mod = record["snapshot"].get("supplemental", {}).get("alert_events") or {}
        alert_events_raw = events_mod.get("data") if events_mod.get("status") == "ok" else []
        rights_mod = record["snapshot"].get("supplemental", {}).get("rights") or {}
        rights_data = rights_mod.get("data") if rights_mod.get("status") == "ok" else None
        now_dt = datetime.now(CST)

        # Enrich change items with step progress, special impacts & alert correlation (B2-B6)
        enriched_change_rows = []
        changes_by_system = {}
        for item in items:
            if item["key"] == "changes" and not item["id"].endswith("-empty") and not item.get("collection_gap"):
                enriched = enrich_change_row(
                    item["raw"],
                    overrides.get(item["raw"].get("orderId")),
                    now_dt=now_dt,
                    alerts=alerts_raw,
                    alert_events=alert_events_raw,
                    rights_data=rights_data,
                )
                item["raw"] = enriched
                enriched_change_rows.append(enriched)
                sys_key = str(enriched.get("system") or "").strip().casefold()
                if sys_key:
                    changes_by_system.setdefault(sys_key, []).append({
                        "orderId": enriched.get("orderId"),
                        "title": enriched.get("title") or "",
                        "stage_label": enriched.get("progress_stage_label"),
                        "current_step_summary": enriched.get("current_step_summary"),
                    })

        # Reverse correlation: attach correlated changes onto alerts items (B5)
        for item in items:
            if item["key"] == "alerts" and not item["id"].endswith("-empty") and not item.get("collection_gap"):
                sys_key = str(item.get("system") or "").strip().casefold()
                matched = []
                for c_sys, c_list in changes_by_system.items():
                    if sys_key and (c_sys == sys_key or c_sys in sys_key or sys_key in c_sys):
                        matched.extend(c_list)
                item["correlated_changes"] = matched[:4]

        selected = [item for item in items if group == "all" or item["key"] == group]
        facets = {plural: sorted({item[field] for item in selected}) for field, plural in (("system", "systems"), ("status", "statuses"), ("level", "levels"))}
        group_total = len(selected)
        query = q.strip().casefold()
        core_target = core_system.strip().upper()
        def matches_bucket(item):
            if not execution_bucket:
                return True
            if item["key"] != "changes":
                return False
            raw = item.get("raw") or {}
            if execution_bucket == "unfinished":
                # Match the dashboard total, including delayed and rolled-back work.
                # Empty placeholders and missing-source acknowledgements have no stage.
                return bool(raw.get("progress_stage")) and raw["progress_stage"] != "completed"
            return raw.get("execution_bucket") == execution_bucket

        selected = [item for item in selected if
                    (not system or item["system"] == system) and (not status or item["status"] == status) and
                    (not level or item["level"] == level) and
                    (not change_group or item["key"] == "changes" and item["raw"].get("group_key") == change_group) and
                    (not execution_mode or item["key"] == "changes" and change_execution_mode(item["raw"]) == execution_mode) and
                    matches_bucket(item) and
                    (not core_target or (
                        item["key"] == "changes" and (
                            item["raw"].get("core_system") == core_target
                            if core_target != "OTHER"
                            else item["raw"].get("core_system") not in CORE_CHANGE_SYSTEMS
                        )
                    )) and
                    (not order_category or item["key"] == "changes" and item["raw"].get("order_category") == order_category) and
                    (not impact_filter or item["key"] == "changes" and matches_impact_filter(item["raw"], impact_filter)) and
                    (check_state == "all" or check_state == "unchecked" and not item["checked"] or
                     check_state == "checked" and item["checked"] or check_state == "annotated" and bool(item["note"].strip())) and
                    (not query or query in " ".join(str(item[field]) for field in ("title", "detail", "system", "status", "level", "reference", "note")).casefold()
                     or (item["key"] == "changes" and (
                         (isinstance(item["raw"].get("title"), str) and query in item["raw"]["title"].casefold()) or
                         query in str(item["raw"].get("current_step_summary") or "").casefold() or
                         query in str(item["raw"].get("not_started_reason") or "").casefold()
                     )))]
        if sort.startswith("time_"):
            selected.sort(key=lambda item: item["time"], reverse=sort == "time_desc")
        else:
            bucket_rank = {"risk_blocked": 0, "in_progress": 1, "not_started": 2, "finished": 3}
            selected.sort(key=lambda item: (
                bucket_rank.get(item["raw"].get("execution_bucket"), 2) if item["key"] == "changes" else
                (1 if item["status"] in ("已关闭", "已完成", "关闭", "完成") else 0)
            ))
        return {
            "id": handover_id, "version": record["version"], "revision": record["revision"],
            "items": selected[(page - 1) * page_size:page * page_size], "total": len(selected),
            "group_total": group_total, "page": page, "page_size": page_size, "facets": facets,
            "progress": self.progress(record, items),
            "change_groups": domain.snapshot_groups(record["snapshot"]),
            "change_board": summarize_change_board(enriched_change_rows),
        }

    def check_result(self, record, compact, changed_ids):
        if not compact:
            return self.get(record["id"])
        return {"id": record["id"], "version": record["version"], "revision": record["revision"],
                "checks": {item_id: record["checks"].get(item_id, False) for item_id in changed_ids},
                "notes": {item_id: record["notes"].get(item_id, "") for item_id in changed_ids},
                "progress": self.progress(record)}

    @staticmethod
    def deletion_block(record, delivery_status, today):
        if record.get("deleted_at"):
            return "记录已在回收站中", "RECORD_IN_TRASH"
        if record.get("is_current") and record["handover_date"] >= today:
            return "当天及未来的日常交接不能移入回收站", "CURRENT_HANDOVER_PROTECTED"
        if delivery_status == "sending":
            return "有推送正在处理，暂不能移入回收站", "DELIVERY_IN_PROGRESS"
        if delivery_status == "unknown":
            return "有推送结果待核实，暂不能移入回收站", "DELIVERY_UNCERTAIN"
        return "", None

    def list(self, day=None, handover=None, *, deleted=False):
        """Fast history list using summary scalar columns with legacy body fallback (G1)."""
        filters, values = ["deleted_at IS NOT NULL" if deleted else "deleted_at IS NULL"], []
        if day:
            filters.append("handover_date=?"); values.append(day.isoformat())
        if handover:
            filters.append("handover=?"); values.append(handover)
        where = " WHERE " + " AND ".join(filters) if filters else ""
        with self.store.connection() as connection:
            rows = connection.execute(
                "SELECT id,handover_date,handover,phase,revision,version,created_at,updated_at,deleted_at,"
                "round_num,is_current_flag,runtime_mode_col,total_items,checked_items,annotated_items,"
                "CASE WHEN round_num IS NULL THEN body ELSE NULL END AS legacy_body,"
                "(SELECT status FROM deliveries WHERE handover_id=handovers.id AND status IN ('sending','unknown') "
                "ORDER BY status LIMIT 1) AS blocking_delivery "
                "FROM handovers" + where + " ORDER BY created_at DESC, rowid DESC LIMIT 100",
                values,
            )
            result = []
            today = datetime.now(CST).date().isoformat()
            for row in rows:
                item = dict(row)
                blocking = item.pop("blocking_delivery")
                legacy_body = item.pop("legacy_body")
                round_num = item.pop("round_num")
                is_curr_flag = item.pop("is_current_flag")
                mode_col = item.pop("runtime_mode_col")
                total_items = item.pop("total_items")
                checked_items = item.pop("checked_items")
                annotated_items = item.pop("annotated_items")

                if round_num is None and legacy_body is not None:
                    record = self.require_runtime(json.loads(legacy_body))
                    record["deleted_at"] = item["deleted_at"]
                    counts = domain.check_counts(record)
                    round_num = record["round"]
                    is_current = bool(record.get("is_current", False))
                    runtime_mode = record["runtime_mode"]
                    total_items, checked_items, annotated_items = counts["total"], counts["checked"], counts["annotated"]
                else:
                    runtime_mode = mode_col or "demo"
                    if runtime_mode != self.runtime_mode:
                        raise DomainError("交接记录或快照所属运行模式与当前服务不一致，不能复用", 409, "RUNTIME_MODE_MISMATCH")
                    is_current = bool(is_curr_flag)
                    record = {"deleted_at": item["deleted_at"], "is_current": is_current, "handover_date": item["handover_date"]}

                reason, _ = self.deletion_block(record, blocking, today)
                result.append({
                    **item,
                    "phase_label": domain.PHASES[row["phase"]],
                    "round": round_num,
                    "can_delete": not bool(reason),
                    "delete_reason": reason,
                    "runtime_mode": runtime_mode,
                    "is_current": is_current,
                    "total": total_items or 0,
                    "checked": checked_items or 0,
                    "annotated": annotated_items or 0,
                })
            return result

    def manage(self, body):
        with self.store.connection(write=True) as connection:
            records = []
            today = datetime.now(CST).date().isoformat()
            for selection in body.records:
                record = self.require_runtime(self.store.get(connection, str(selection.id), include_deleted=True))
                self.store.check_version(record, selection.expected_version)
                if body.action == "trash":
                    delivery = connection.execute("SELECT status FROM deliveries WHERE handover_id=? AND status IN ('sending','unknown') "
                                                  "ORDER BY status LIMIT 1", (record["id"],)).fetchone()
                    reason, code = self.deletion_block(record, delivery["status"] if delivery else None, today)
                    if reason:
                        raise DomainError(reason, 409, code)
                elif record["deleted_at"] is None:
                    raise DomainError("记录不在回收站中，请刷新后重试", 409, "RECORD_NOT_IN_TRASH")
                records.append(record)
            for record in records:
                record["deleted_at"] = domain.now() if body.action == "trash" else None
                if body.action == "trash":
                    self.reminders.stop(connection, record)
                message = "已移入回收站，未确认提醒已停止。" if body.action == "trash" else "已从回收站恢复；未自动重启提醒或发送消息。"
                self.store.save(connection, record, message)
                self.store.audit(connection, "handover." + body.action, "handover", record["id"], message)
            return {"action": body.action, "affected_ids": [record["id"] for record in records]}

    def version(self, handover_id, revision, info=None):
        with self.store.connection() as connection:
            self.read_record(connection, handover_id)
            row = connection.execute("SELECT body,blob_hash FROM snapshots WHERE handover_id=? AND revision=?",
                                     (handover_id, revision)).fetchone()
            if not row:
                raise DomainError("该版本快照不存在", 404, "NOT_FOUND")
            archived = self.require_runtime(self.store.load_snapshot_row(connection, row))
            if info is not None:
                module = archived["snapshot"]["supplemental"].get(info)
                if module is None:
                    raise DomainError("该版本没有此模块", 404, "NOT_FOUND")
                return module
            archived["exception_items"] = domain.exception_items(archived)
            archived["collection_gaps"] = domain.collection_gaps(archived)
            archived["change_groups"] = domain.snapshot_groups(archived["snapshot"])
            overrides = self.change_tracking.overrides_map(connection)
            alerts = archived["snapshot"].get("raw", {}).get("alerts") or []
            rights_mod = archived["snapshot"].get("supplemental", {}).get("rights") or {}
            rights_data = rights_mod.get("data") if rights_mod.get("status") == "ok" else None
            enriched = [enrich_change_row(r, overrides.get(r.get("orderId")), alerts=alerts, rights_data=rights_data)
                        for r in domain.rows(archived["snapshot"], "changes")]
            archived["change_board"] = summarize_change_board(enriched)
            return archived

    def _merge_ledger_todos(self, snapshot, scenario):
        """Merge open show_in_handover=1 native ledger issues into snapshot todos (A2/A3)."""
        if scenario in ("empty", "failed", "demo30"):
            return
        ledger_todos = self.issues.active_handover_todos()
        if not ledger_todos:
            return
        req = next((item for item in snapshot["requests"] if item["key"] == "todos"), None)
        if req is None:
            return
        if req["status"] == "ok":
            existing = snapshot["raw"].get("todos") or []
            seen_keys = {str(r.get("jira_key") or "").strip() for r in ledger_todos if r.get("jira_key")}
            merged = list(ledger_todos) + [r for r in existing if str(r.get("jira_key") or "").strip() not in seen_keys]
            snapshot["raw"]["todos"] = merged
        elif req["status"] == "unconfigured":
            # In production once legacy registration page is retired, native ledger becomes the source!
            snapshot["raw"]["todos"] = ledger_todos
            req["status"] = "ok"
            req["source"] = "upstream" if self.runtime_mode == "production" else "sample"
            req["message"] = "已读取本地交接事项台账（值班待办）"

    def collect(self, day, handover, scenario):
        snapshot = collect_snapshot(self.collector, self.duty_provider, day, handover, scenario, self.runtime_mode)
        self._merge_ledger_todos(snapshot, scenario)
        snapshot["supplemental"] = collect_supplemental(self.runtime_mode, day, handover)
        if "maintenance" in snapshot["supplemental"]:
            snapshot["supplemental"]["maintenance"] = filter_maintenance(
                snapshot["supplemental"]["maintenance"], day, handover, datetime.fromisoformat(domain.now()))
        snapshot["exception_scope"] = uuid4().hex
        snapshot["items"] = domain.snapshot_items(snapshot, handover)
        return snapshot

    def open_current(self, day, handover):
        request_id = uuid5(NAMESPACE_URL, f"ops-handover:current:{day.isoformat()}:{handover}")
        body = CreateHandover(request_id=request_id, handover_date=day, handover=handover)
        with self.store.current_collection_lock(handover):
            return self.create(body, current=True)

    def create(self, body, *, current=False, compact=False):
        self.require_scenario(body.scenario)
        request_id = str(body.request_id)
        creation = body.to_dict(exclude={"request_id"})
        with self.store.connection() as connection:
            existing = connection.execute("SELECT id,deleted_at FROM handovers WHERE request_id=?", (request_id,)).fetchone()
        if existing:
            if existing["deleted_at"] is not None:
                raise DomainError("该创建请求的记录已移入回收站，请先恢复原记录", 409, "RECORD_IN_TRASH")
            result = self.get(existing["id"], summary=current or compact)
            if result["creation"] != creation or result["is_current"] != current:
                raise DomainError("同一创建请求不能更换交接参数", 409, "IDEMPOTENCY_CONFLICT")
            return result
        snapshot = self.collect(body.handover_date, body.handover, body.scenario)
        record = {"id": str(uuid4()), "creation": creation, **creation, "snapshot": snapshot,
                  "is_current": current, "runtime_mode": self.runtime_mode, "deleted_at": None,
                  "phase": "DRAFT", "revision": 1, "version": 1, "round": 0,
                  "last_submitted_revision": None, "previous_submitted_revision": None,
                  "picks": {}, "manuals": [], "advice_state": None, "brief_item_ids": [], "checks": {}, "notes": {},
                  "notice_edits": {}, "exception_reasons": {}, "inherited_reason_ids": [], "collection_exceptions": {},
                  "deadline": None, "confirmed_at": None, "rejection": None,
                  "created_at": domain.now(), "updated_at": domain.now()}
        with self.store.connection(write=True) as connection:
            existing = connection.execute("SELECT id,body,deleted_at FROM handovers WHERE request_id=?", (request_id,)).fetchone()
            if existing:
                if existing["deleted_at"] is not None:
                    raise DomainError("该创建请求的记录已移入回收站，请先恢复原记录", 409, "RECORD_IN_TRASH")
                saved = self.require_runtime(json.loads(existing["body"]))
                if saved["creation"] != creation or saved.get("is_current", False) != current:
                    raise DomainError("同一创建请求不能更换交接参数", 409, "IDEMPOTENCY_CONFLICT")
                handover_id = existing["id"]
            else:
                self.store.insert(connection, record, request_id)
                handover_id = record["id"]
        return self.get(handover_id, summary=current or compact)

    def mutable(self, connection, handover_id, expected_version, phases=None):
        record = self.read_record(connection, handover_id)
        self.require_scenario(record["scenario"])
        self.store.check_version(record, expected_version)
        self.reminders.recover_expired(connection)
        self.store.ensure_not_sending(connection, record)
        if phases and record["phase"] not in phases:
            raise DomainError("当前交接状态不允许此操作", 409, "INVALID_STATE")
        return record

    @staticmethod
    def require_data(record):
        covered = {gap["key"] for gap in domain.collection_gaps(record)
                   if gap["key"] in ("inspection", "alerts", "changes", "todos")}
        failures = [item["label"] for item in record["snapshot"]["requests"]
                    if item["status"] != "ok" and item["key"] not in covered]
        if failures:
            raise DomainError("采集未完整成功，请重新采集：" + "、".join(failures), 422, "COLLECTION_FAILED")

    @staticmethod
    def require_people(record):
        missing = [label for role, label in (("outgoing", "交班人"), ("incoming", "接班人"))
                   if domain.role_person(record, role)["kind"] != "ok"]
        if missing:
            raise DomainError("请先指定" + "、".join(missing) + "后再继续交接", 422, "HANDOVER_PEOPLE_REQUIRED")

    @staticmethod
    def require_exception_reasons(record):
        missing = [item for item in domain.exception_items(record) if not item["reason"].strip()]
        if missing:
            raise DomainError(f"请先填写 {len(missing)} 项异常原因，再发起交班推送", 422, "EXCEPTION_REASONS_REQUIRED")

    def update(self, handover_id, body, *, compact=False):
        if self.runtime_mode == "production" and (body.advice_state is not None or any(item.source == "AI 演示" for item in body.manuals)):
            raise DomainError("生产模式不接受 AI 演示建议或演示补充事项", 403, "DEMO_CONTENT_DISABLED")
        with self.store.connection(write=True) as connection:
            record = self.mutable(connection, handover_id, body.expected_version, ("DRAFT", "REJECTED"))
            duty = record["snapshot"]["duty"]
            picks = body.picks if "picks" in body.model_fields_set else record["picks"]
            advice = body.advice_state if "advice_state" in body.model_fields_set else record["advice_state"]
            for role, key in body.picks.items():
                if not duty or key not in [member_key(person) for person in duty[role]["members"]]:
                    raise DomainError("所选交接人不在对应班次排班中", 422, "INVALID_PERSON")
            manuals = [{**item.to_dict(), "id": str(item.id or uuid4())} for item in body.manuals]
            if "manuals" not in body.model_fields_set:
                manuals = record["manuals"]
            if len({item["id"] for item in manuals}) != len(manuals):
                raise DomainError("补充事项标识重复", 422, "DUPLICATE_MANUAL")
            valid_brief_ids = {item["id"] for item in domain.confirmation_items({**record, "manuals": manuals})
                               if item["key"] == "todos" and item["id"] != "todos-empty" and not item.get("collection_gap")}
            brief_ids = body.brief_item_ids if body.brief_item_ids is not None else [item_id for item_id in record.get("brief_item_ids", []) if item_id in valid_brief_ids]
            if len(set(brief_ids)) != len(brief_ids) or any(item_id not in valid_brief_ids for item_id in brief_ids):
                raise DomainError("简报重点必须为当前版本中的待办且不能重复", 422, "INVALID_BRIEF_ITEMS")
            reasons = dict(record.get("exception_reasons", {}))
            inherited_ids = list(record.get("inherited_reason_ids", []))
            valid_ids = {item["id"] for item in domain.exception_items(record)}
            for item_id, reason in body.exception_reasons.items():
                if item_id not in valid_ids:
                    raise DomainError("异常事项不属于当前采集快照", 422, "INVALID_EXCEPTION_ITEM")
                if reason != reasons.get(item_id, ""):
                    message = reason_error(reason)
                    if message:
                        raise DomainError(message, 422, "INVALID_EXCEPTION_REASON")
                if reason:
                    reasons[item_id] = reason
                else:
                    reasons.pop(item_id, None)
                if item_id in inherited_ids:
                    inherited_ids.remove(item_id)
            collection_exceptions = dict(record.get("collection_exceptions", {}))
            failed_keys = {item["key"] for item in record["snapshot"]["requests"]
                           if item["status"] != "ok" and item["key"] in ("inspection", "alerts", "changes", "todos")}
            for key, note in body.collection_exceptions.items():
                if key not in failed_keys:
                    raise DomainError("缺项说明只能用于当前采集失败的业务来源", 422, "INVALID_COLLECTION_EXCEPTION")
                message = reason_error(note)
                if message:
                    raise DomainError(message, 422, "INVALID_COLLECTION_EXCEPTION")
                if note:
                    collection_exceptions[key] = note
                else:
                    collection_exceptions.pop(key, None)
            if (record["picks"], record["manuals"], record["advice_state"], record.get("brief_item_ids", []), record.get("exception_reasons", {}), record.get("collection_exceptions", {}), record.get("inherited_reason_ids", [])) != (picks, manuals, advice, brief_ids, reasons, collection_exceptions, inherited_ids):
                if record["phase"] == "REJECTED":
                    self.store.archive_round(connection, record, "rejected")
                record.update(picks=picks, manuals=manuals, advice_state=advice, brief_item_ids=brief_ids,
                              exception_reasons=reasons, inherited_reason_ids=inherited_ids,
                              collection_exceptions=collection_exceptions, checks={}, notes={})
                record["revision"] += 1
                self.store.save(connection, record, f"交接内容已保存为 V{record['revision']}，旧版本与推送回执保留在历史中。", snapshot=True)
        return self.get(handover_id, summary=compact)

    def update_notice(self, handover_id, body):
        with self.store.connection(write=True) as connection:
            record = self.read_record(connection, handover_id)
            self.require_scenario(record["scenario"])
            self.store.check_version(record, body.expected_version)
            if body.context != domain.notice_context(record):
                raise DomainError("通知阶段或采集版本已变化，请重新读取当前消息后再编辑", 409, "STALE_NOTICE_CONTEXT")
            if connection.execute("SELECT 1 FROM deliveries WHERE task_id=?", (domain.task_id(record, "notice"),)).fetchone():
                raise DomainError(NOTICE_LOCK_REASON, 409, "MESSAGE_LOCKED")
            self.reminders.recover_expired(connection)
            self.store.ensure_not_sending(connection, record)
            edits = record.setdefault("notice_edits", {})
            if body.content is None:
                edits.pop(body.context, None)
            else:
                edits[body.context] = body.content
            self.store.save(connection, record, f"{body.context} 消息正文" + ("已恢复自动生成。" if body.content is None else "已编辑保存。"))
        return self.get(handover_id, summary=True)

    def recollect(self, handover_id, body, *, compact=False):
        with self.store.connection(write=True) as connection:
            previous = self.mutable(connection, handover_id, body.expected_version)
        scenario = body.scenario or previous["scenario"]
        self.require_scenario(scenario)
        if previous.get("is_current") and scenario != "sample":
            raise DomainError("本次交接不能切换为联调模拟场景，请使用独立测试记录", 403, "CURRENT_SCENARIO_LOCKED")
        snapshot = self.collect(date.fromisoformat(previous["handover_date"]), previous["handover"], scenario)
        with self.store.connection(write=True) as connection:
            record = self.mutable(connection, handover_id, body.expected_version)
            self._replace_snapshot(connection, record, snapshot, scenario, "重新采集")
        return self.get(handover_id, summary=compact)

    def recollect_module(self, handover_id, body, *, compact=False):
        """Re-collect a single module while preserving all other modules & filled reasons (C4)."""
        module = body.module
        with self.store.connection(write=True) as connection:
            previous = self.mutable(connection, handover_id, body.expected_version, ("DRAFT", "REJECTED", "PENDING_CONFIRM"))
        day = date.fromisoformat(previous["handover_date"])
        handover = previous["handover"]
        scenario = previous["scenario"]

        if module == "rights" and handover != "evening":
            raise DomainError("高权工单仅在晚班交接中采集", 422, "INVALID_MODULE")

        new_snapshot = json.loads(encode(previous["snapshot"]))
        if module in ("inspection", "alerts", "changes", "todos", "duty"):
            _, value, req_meta = collect_single_source(self.collector, self.duty_provider, module, day, handover, scenario)
            if module == "duty":
                new_snapshot["duty"] = value
            else:
                if req_meta["status"] == "ok":
                    new_snapshot["raw"][module] = value
                else:
                    new_snapshot["raw"].pop(module, None)
            replaced = False
            for idx, req in enumerate(new_snapshot["requests"]):
                if req["key"] == module:
                    new_snapshot["requests"][idx] = req_meta
                    replaced = True
                    break
            if not replaced:
                new_snapshot["requests"].append(req_meta)
            if module == "todos":
                self._merge_ledger_todos(new_snapshot, scenario)
        else:
            supp_result = collect_single_supplemental(self.runtime_mode, module, day, handover)
            if module == "maintenance":
                supp_result = filter_maintenance(supp_result, day, handover, datetime.fromisoformat(domain.now()))
            new_snapshot.setdefault("supplemental", {})[module] = supp_result

        new_snapshot["fetched_at"] = datetime.now(CST).isoformat(timespec="seconds")
        new_snapshot["exception_scope"] = uuid4().hex
        new_snapshot["items"] = domain.snapshot_items(new_snapshot, handover)

        with self.store.connection(write=True) as connection:
            record = self.mutable(connection, handover_id, body.expected_version, ("DRAFT", "REJECTED", "PENDING_CONFIRM"))
            self._replace_snapshot(connection, record, new_snapshot, scenario, "单模块重试（{}）".format(module))
            self.store.audit(connection, "handover.recollect_module", "handover", handover_id,
                             "单模块重试采集：{}".format(module))
        return self.get(handover_id, summary=compact)

    def _replace_snapshot(self, connection, record, snapshot, scenario, label):
        old_record = json.loads(encode(record))
        picks = {role: key for role, key in record["picks"].items() if snapshot["duty"] and
                 any(member_key(person) == key for person in snapshot["duty"][role]["members"])}
        self.reminders.stop(connection, record)
        self.store.archive_round(connection, record, "recollected")
        record.update(snapshot=snapshot, scenario=scenario, picks=picks, exception_reasons={},
                      inherited_reason_ids=[], collection_exceptions={}, checks={}, notes={},
                      phase="DRAFT", deadline=None, confirmed_at=None, rejection=None)
        # Smart carry-over of matching exception reasons by business key (D1)
        inherited_reasons, inherited_ids = _inherit_exception_reasons(old_record, record)
        record["exception_reasons"] = inherited_reasons
        record["inherited_reason_ids"] = inherited_ids
        valid_brief_ids = {item["id"] for item in domain.confirmation_items(record)
                           if item["key"] == "todos" and not item.get("collection_gap")}
        record["brief_item_ids"] = [item_id for item_id in record.get("brief_item_ids", []) if item_id in valid_brief_ids]
        record["revision"] += 1
        carry_note = f"已自动沿用 {len(inherited_ids)} 项匹配异常原因（请核实）；" if inherited_ids else ""
        self.store.save(connection, record, f"{label}保存为 V{record['revision']}；{carry_note}保留本班补充，需重新推送和核对。", snapshot=True)

    def _refresh_maintenance_snapshot(self, connection, record):
        if record["phase"] in ("DRAFT", "READY") and connection.execute(
                "SELECT 1 FROM deliveries WHERE handover_id=? AND task_id IN (?,?) LIMIT 1",
                (record["id"], domain.task_id(record, "brief"), domain.task_id(record, "notice"))).fetchone():
            return None
        snapshot = record["snapshot"]
        module = snapshot["supplemental"].get("maintenance")
        filtered = filter_maintenance(module, date.fromisoformat(record["handover_date"]),
                                      record["handover"], datetime.fromisoformat(domain.now()))
        if filtered is None or filtered.get("data") == module.get("data"):
            return None
        if record["phase"] == "REJECTED":
            self.store.archive_round(connection, record, "rejected")
        old_context = domain.notice_context(record)
        edited = record.get("notice_edits", {}).get(old_context)
        snapshot["supplemental"]["maintenance"] = filtered
        for item in snapshot["items"]:
            if item["id"] == "maintenance-review":
                item["detail"] = "本次共 {} 条".format(len(filtered["data"]))
        record["revision"] += 1
        if record["phase"] == "READY":
            record["last_submitted_revision"] = record["revision"]
        if edited is not None:
            record["notice_edits"][domain.notice_context(record)] = edited
        message = "维护通告已按交接当天及当前时间更新为 V{}，请重新核对预览。".format(record["revision"])
        if edited is not None:
            message += "已保留手工编辑的文字，请核对其中的维护内容。"
        self.store.save(connection, record, message, snapshot=True)
        return message

    def refresh_maintenance(self, handover_id, body, *, compact=False):
        with self.store.connection(write=True) as connection:
            record = self.mutable(connection, handover_id, body.expected_version, ("DRAFT", "REJECTED", "READY"))
            self._refresh_maintenance_snapshot(connection, record)
        return self.get(handover_id, summary=compact)

    def submit(self, handover_id, body, *, compact=False):
        maintenance_message = None
        with self.store.connection(write=True) as connection:
            record = self.mutable(connection, handover_id, body.expected_version, ("DRAFT", "REJECTED", "READY"))
            maintenance_message = self._refresh_maintenance_snapshot(connection, record)
            if maintenance_message is None:
                self.require_data(record)
                self.require_people(record)
                if record["phase"] != "READY":
                    self.require_exception_reasons(record)
                    for item in domain.exception_items(record):
                        message = reason_error(item["reason"])
                        if message:
                            raise DomainError(item["title"] + "：" + message, 422, "INVALID_EXCEPTION_REASON")
                    if record["phase"] == "REJECTED":
                        self.store.archive_round(connection, record, "rejected")
                    record.update(phase="READY", checks={}, notes={}, deadline=None, confirmed_at=None,
                                  previous_submitted_revision=record["last_submitted_revision"], last_submitted_revision=record["revision"])
                    record["round"] += 1
                    record["paired_round"] = record["round"]
                    self.store.save(connection, record, f"V{record['revision']} 第 {record['round']} 轮已发起，等待图片和通知推送。")
                    self.store.audit(connection, "handover.submit", "handover", handover_id,
                                     f"发起 V{record['revision']} 第 {record['round']} 轮交班")
        if maintenance_message is not None:
            raise DomainError(maintenance_message, 409, "MAINTENANCE_UPDATED")
        return self.get(handover_id, summary=compact)

    def reject(self, handover_id, body, *, compact=False):
        """Controlled incoming-shift reject workflow (D4)."""
        with self.store.connection(write=True) as connection:
            record = self.mutable(connection, handover_id, body.expected_version, ("PENDING_CONFIRM",))
            self.reminders.stop(connection, record)
            record.update(
                phase="REJECTED",
                deadline=None,
                rejection={"category": body.category, "reason": body.reason, "at": domain.now()},
            )
            msg = f"第 {record['round']} 轮已被接班人退回（{body.category}），未确认提醒已停止。"
            self.store.save(connection, record, msg)
            self.store.audit(connection, "handover.reject", "handover", handover_id, msg,
                             metadata={"category": body.category, "round": record["round"]})
        return self.get(handover_id, summary=compact)

    def check(self, handover_id, body, *, compact=False):
        with self.store.connection(write=True) as connection:
            record = self.mutable(connection, handover_id, body.expected_version, ("PENDING_CONFIRM",))
            if body.item_id not in {item["id"] for item in domain.confirmation_items(record)}:
                raise DomainError("核对项不属于当前版本", 422, "INVALID_CHECK")
            if body.checked is None and body.note is None:
                raise DomainError("请提供核对状态或批注", 422, "EMPTY_CHECK")
            if body.checked is not None:
                record["checks"][body.item_id] = body.checked
            if body.note is not None:
                record["notes"][body.item_id] = body.note
            self.store.save(connection, record)
        return self.check_result(record, compact, [body.item_id])

    def bulk_check(self, handover_id, body, *, compact=False):
        with self.store.connection(write=True) as connection:
            record = self.mutable(connection, handover_id, body.expected_version, ("PENDING_CONFIRM",))
            items = [item for item in domain.confirmation_items(record) if body.group == "all" or item["key"] == body.group]
            if body.module_count is not None:
                source = next((item for item in record["snapshot"]["requests"] if item["key"] == body.group), None)
                if not source or source["status"] != "ok":
                    raise DomainError("采集缺项必须阅读说明并逐项确认", 422, "INDIVIDUAL_CHECK_REQUIRED")
                items = [item for item in items if record["checks"].get(item["id"]) is not True]
                if len(items) != body.module_count:
                    raise DomainError("模块待核对数量已变化，请刷新并重新确认范围", 409, "STALE_CHECK_SCOPE")
            else:
                wanted = set(body.item_ids)
                if len(wanted) != len(body.item_ids) or not wanted.issubset({item["id"] for item in items}):
                    raise DomainError("所选核对项不属于当前版本或分类，或包含重复 ID", 422, "INVALID_CHECK")
                items = [item for item in items if item["id"] in wanted]
            if any(item.get("collection_gap") or item["id"].startswith("collection-gap-") for item in items):
                raise DomainError("采集缺项必须阅读说明并逐项确认", 422, "INDIVIDUAL_CHECK_REQUIRED")
            if any(item["id"] == "rights-review" for item in items):
                raise DomainError("请单独确认权限申请清单为空或待核实", 422, "INDIVIDUAL_CHECK_REQUIRED")
            for item in items:
                record["checks"][item["id"]] = body.checked
            self.store.save(connection, record)
        return self.check_result(record, compact, [item["id"] for item in items])

    def confirm(self, handover_id, body, *, compact=False):
        with self.store.connection(write=True) as connection:
            record = self.mutable(connection, handover_id, body.expected_version, ("PENDING_CONFIRM",))
            self.require_data(record)
            self.require_people(record)
            items = domain.confirmation_items(record)
            if not all(record["checks"].get(item["id"]) is True for item in items):
                raise DomainError("请完成所有核对项后再确认", 422, "INCOMPLETE_CHECKS")
            annotated = any(record["notes"].get(item["id"], "").strip() for item in items)
            self.reminders.stop(connection, record)
            record.update(phase="CONFIRMED_WITH_NOTE" if annotated else "CONFIRMED", confirmed_at=domain.now(), deadline=None)
            self.store.save(connection, record, f"第 {record['round']} 轮已确认，核对结果与批注已保存。")
            self.store.archive_round(connection, record, "confirmed")
            incoming = domain.role_person(record, "incoming")["name"]
            self.store.audit(connection, "handover.confirm", "handover", handover_id,
                             f"接班人 {incoming} 确认完成第 {record['round']} 轮交接", actor=incoming)
        return self.get(handover_id, summary=compact)

    @staticmethod
    def png(content):
        if not content or not content.startswith("data:image/png;base64,"):
            raise DomainError("请提供本版本生成的 PNG 图片", 422, "INVALID_IMAGE")
        try:
            data = base64.b64decode(content.split(",", 1)[1], validate=True)
            if not 24 <= len(data) <= 8_000_000 or data[:8] != b"\x89PNG\r\n\x1a\n" or data[12:16] != b"IHDR":
                raise ValueError()
            width, height = struct.unpack(">II", data[16:24])
            if not 0 < width <= 10000 or not 0 < height <= 50000:
                raise ValueError()
            return data
        except (ValueError, struct.error) as error:
            raise DomainError("图片不是有效 PNG 或超过大小限制", 422, "INVALID_IMAGE") from error

    def resolve_delivery(self, handover_id, kind, body, *, compact=False):
        """Manually resolve a stuck 'unknown' delivery after external verification (F2)."""
        with self.store.connection(write=True) as connection:
            record = self.mutable(connection, handover_id, body.expected_version)
            row = connection.execute(
                "SELECT * FROM deliveries WHERE task_id=? AND handover_id=? AND kind=?",
                (body.task_id, handover_id, kind),
            ).fetchone()
            if not row or row["status"] != "unknown":
                raise DomainError("仅支持人工核实状态为「结果未知」的推送任务", 409, "DELIVERY_NOT_UNKNOWN")
            stamp = domain.now()
            if body.resolution == "confirmed_sent":
                receipt = {
                    "status": "manual_verified",
                    "receipt_id": "manual-" + uuid4().hex,
                    "task_id": body.task_id,
                    "group_id": row["group_id"],
                    "note": body.note,
                    "at": stamp,
                }
                connection.execute(
                    "UPDATE deliveries SET status='success',receipt=?,error=NULL,updated_at=? WHERE task_id=?",
                    (encode(receipt), stamp, body.task_id),
                )
                if record["phase"] == "READY":
                    tasks = [domain.task_id(record, key) for key in ("brief", "notice")]
                    complete = connection.execute("SELECT COUNT(*) FROM deliveries WHERE task_id IN (?,?) AND status='success'", tasks).fetchone()[0] == 2
                    if complete:
                        record.update(phase="PENDING_CONFIRM", deadline=(datetime.now(CST) + timedelta(minutes=30)).isoformat(timespec="seconds"))
                        self.reminders.start(connection, record)
                msg = f"人工核实任务 {body.task_id} 已送达：{body.note}"
            else:
                err = "人工核实外部未送达，已解锁重试：" + body.note
                connection.execute(
                    "UPDATE deliveries SET status='failed',error=?,updated_at=? WHERE task_id=?",
                    (err, stamp, body.task_id),
                )
                msg = f"人工核实任务 {body.task_id} 未送达，已允许重新推送：{body.note}"
            self.store.save(connection, record, msg)
            self.store.audit(connection, "delivery.resolve", "delivery", body.task_id, msg,
                             metadata={"resolution": body.resolution})
        return self.get(handover_id, summary=compact)

    def push(self, handover_id, kind, body, *, compact=False):
        with ExitStack() as locks:
            return self._push(handover_id, kind, body, compact, locks)

    def _push(self, handover_id, kind, body, compact, locks):
        if body.failure_mode != "success" and not self.test_tools_enabled:
            raise DomainError("仅测试环境允许模拟推送失败", 403, "TEST_TOOLS_DISABLED")
        maintenance_message = None
        png_bytes = None
        with self.store.connection(write=True) as connection:
            record = self.read_record(connection, handover_id)
            self.require_scenario(record["scenario"])
            task = domain.task_id(record, kind)
            existing = connection.execute("SELECT * FROM deliveries WHERE task_id=?", (task,)).fetchone()
            if existing and existing["status"] == "success":
                if kind == "brief" and body.image is not None and body.image != existing["content"]:
                    raise DomainError("同一版本不能覆盖已推送图片，请重新采集或修改内容生成新版本", 409, "IDEMPOTENCY_CONFLICT")
                duplicate = True
            else:
                duplicate = False
                self.store.check_version(record, body.expected_version)
                self.reminders.recover_expired(connection)
                self.store.ensure_not_sending(connection, record)
                self.require_data(record)
                if record["phase"] == "READY":
                    self.require_people(record)
                if existing and existing["status"] == "unknown":
                    raise DomainError("上次推送结果未知，需核实后处理，不能直接重发", 409, "DELIVERY_UNCERTAIN")
                if not existing and record["phase"] == "READY":
                    maintenance_message = self._refresh_maintenance_snapshot(connection, record)
                if maintenance_message is None:
                    if not existing and (kind == "brief" or record["phase"] in ("DRAFT", "READY", "PENDING_CONFIRM")):
                        if domain.exception_gate_active(record):
                            self.require_exception_reasons(record)
                        if record["phase"] != "READY":
                            raise DomainError("请先发起交班，再依次推送本轮图片和交接通知", 409, "MESSAGE_NOT_READY")
                    group_id = existing["group_id"] if existing else self._push_settings(connection)["group_id"]
                    if kind == "notice" and record["phase"] == "READY":
                        image = connection.execute("SELECT status,group_id,receipt FROM deliveries WHERE task_id=?",
                                                   (domain.task_id(record, "brief"),)).fetchone()
                        if not image or image["status"] != "success":
                            raise DomainError("请先完成本轮图片推送", 409, "IMAGE_REQUIRED")
                        if not existing:
                            group_id = self.decorate_delivery(dict(image))["group_id"]
                            if not group_id:
                                raise DomainError("已发图片的接收群未知，不能向其他群发送交班文字", 409, "DELIVERY_TARGET_UNKNOWN")
                    if existing and not group_id:
                        raise DomainError("旧推送任务未保存接收群，不能使用当前默认群重试；请核实后生成新版本", 409, "DELIVERY_TARGET_UNKNOWN")
                    if not group_id:
                        raise DomainError("尚未配置接收群，请先在推送设置中保存群 groupId 后重试", 422, "PUSH_GROUP_REQUIRED")
                    if not existing and not re.fullmatch(r"[0-9]{1,200}", group_id):
                        raise DomainError("默认群 groupId 须为 1—200 位数字字符串，请在推送设置中重新配置", 422, "INVALID_PUSH_GROUP")
                    push_mode = self.messenger.mode_for_group(group_id)
                    if kind == "notice" and not existing:
                        self._attach_notice_context(connection, record)
                    content = ((body.image if body.image is not None else existing["content"] if existing else None)
                               if kind == "brief" else existing["content"] if existing else domain.edited_notice(record, push_mode))
                    if kind == "brief":
                        png_bytes = self.png(content)
                    digest = hashlib.sha256(content.encode()).hexdigest()
                    if existing and existing["content_hash"] != digest:
                        raise DomainError("同一推送任务内容发生变化，不能复用原任务", 409, "IDEMPOTENCY_CONFLICT")
                    lock_path = self.store.try_push_lock(locks, task)
                    if lock_path is None:
                        raise DomainError("有推送正在处理", 409, "DELIVERY_IN_PROGRESS")
                    if existing:
                        connection.execute("UPDATE deliveries SET status='sending',attempts=attempts+1,error=NULL,updated_at=? WHERE task_id=?", (domain.now(), task))
                    else:
                        connection.execute("INSERT INTO deliveries(task_id,handover_id,revision,stage,kind,status,content,content_hash,attempts,group_id,created_at,updated_at) VALUES(?,?,?,?,?,'sending',?,?,1,?,?,?)",
                                           (task, handover_id, record["revision"], domain.notice_stage(record), kind, content, digest, group_id, domain.now(), domain.now()))
                    if kind == "brief" and png_bytes is not None:
                        self.store.save_brief_image(connection, task, handover_id, record["revision"], digest, png_bytes)
        if maintenance_message is not None:
            raise DomainError(maintenance_message, 409, "MAINTENANCE_UPDATED")
        if duplicate:
            return self.get(handover_id, summary=compact)
        receipt, error, status = None, None, "success"
        try:
            if kind == "brief":
                receipt = self.messenger.send_image(png_bytes or self.png(content), task_id=task, failure_mode=body.failure_mode, group_id=group_id)
            else:
                receipt = self.messenger.send_text(content, task_id=task,
                                                   recipients=domain.notification_recipients(record), failure_mode=body.failure_mode, group_id=group_id)
            if not isinstance(receipt, dict) or receipt.get("status") not in ("simulated", "sent") or not receipt.get("receipt_id"):
                raise RuntimeError("invalid receipt")
            if self.runtime_mode == "production" and receipt["status"] != "sent":
                raise RuntimeError("production receipt must be verified")
        except DeliveryRejected as failure:
            status, error = "failed", str(failure)
        except Exception:
            status, error = "unknown", "推送结果未知，已保留任务和内容，请核实外部发送结果后处理"
        with self.store.connection(write=True) as connection:
            record = self.read_record(connection, handover_id)
            connection.execute("UPDATE deliveries SET status=?,receipt=?,error=?,updated_at=? WHERE task_id=?",
                               (status, encode(receipt) if status == "success" else None, error, domain.now(), task))
            if status == "success" and record["phase"] == "READY":
                tasks = [domain.task_id(record, key) for key in ("brief", "notice")]
                complete = connection.execute("SELECT COUNT(*) FROM deliveries WHERE task_id IN (?,?) AND status='success'", tasks).fetchone()[0] == 2
                if complete:
                    record.update(phase="PENDING_CONFIRM", deadline=(datetime.now(CST) + timedelta(minutes=30)).isoformat(timespec="seconds"))
                    self.reminders.start(connection, record)
            label = "图片简报" if kind == "brief" else "交接信息"
            message = f"V{record['revision']} 第 {record['round']} 轮{label}" + (("模拟推送成功。" if push_mode == "simulated" else "推送成功。") if status == "success" else "未完成：" + error)
            self.store.save(connection, record, message)
            self.store.audit(connection, "delivery.push", "delivery", task, message, metadata={"status": status, "kind": kind})
            lock_path.unlink(missing_ok=True)
        if status != "success":
            raise DomainError(error, 502, "DELIVERY_FAILED" if status == "failed" else "DELIVERY_UNCERTAIN")
        return self.get(handover_id, summary=compact)

    def image(self, handover_id, revision):
        with self.store.connection() as connection:
            record = self.read_record(connection, handover_id)
            revision = revision or record["revision"]
            blob_row = connection.execute(
                "SELECT png_blob FROM brief_images WHERE handover_id=? AND revision=? ORDER BY rowid DESC LIMIT 1",
                (handover_id, revision),
            ).fetchone()
            if blob_row is not None and blob_row["png_blob"]:
                return bytes(blob_row["png_blob"])
            row = connection.execute("SELECT content FROM deliveries WHERE handover_id=? AND revision=? AND kind='brief' ORDER BY rowid DESC LIMIT 1",
                                     (handover_id, revision)).fetchone()
            if not row:
                raise DomainError("该版本尚未保存图片", 404, "NOT_FOUND")
            return self.png(row["content"])

    # --- V5.2 Copilot endpoints ---
    def shift_diff(self, handover_id):
        with self.store.connection() as connection:
            record = self.read_record(connection, handover_id)
        return copilot.compute_shift_diff(self.store, record)

    def briefing(self, handover_id):
        with self.store.connection() as connection:
            record = self.read_record(connection, handover_id)
            enriched_changes = self._enriched_changes(connection, record)
        board = summarize_change_board(enriched_changes)
        diff = copilot.compute_shift_diff(self.store, record)
        controls = self.controls.list()
        return copilot.generate_briefing(record, diff, board, controls)

    def change_ai_summary(self, handover_id):
        with self.store.connection() as connection:
            record = self.read_record(connection, handover_id)
            enriched_changes = self._enriched_changes(connection, record)
        board = summarize_change_board(enriched_changes)
        ai_runtime = self.ai_settings.runtime_config()
        return copilot.generate_change_summary(record, board, ai_runtime=ai_runtime)

    def similar_history(self, handover_id, system="", query="", limit=5):
        with self.store.connection() as connection:
            record = self.read_record(connection, handover_id)
        return {"items": copilot.find_similar_history(self.store, record, system=system, query=query, limit=limit)}

    def draft_reason(self, handover_id, item_id):
        with self.store.connection() as connection:
            record = self.read_record(connection, handover_id)
        result = copilot.draft_exception_reason(self.store, record, item_id)
        if result is None:
            raise DomainError("未找到对应的异常事项", 404, "NOT_FOUND")
        return result
