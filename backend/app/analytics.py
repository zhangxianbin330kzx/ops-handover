"""运维质量度量看板、合规审计导出与数据源只读自检（F3 / G3）。"""
from collections import Counter, defaultdict
from datetime import datetime, timedelta
import json
from time import monotonic

from backend import site_adapters, site_config
from . import assistant_gateway, domain
from .changes import execution_mode as change_execution_mode
from .errors import IntegrationNoData, IntegrationNotConfigured
from .integrations.collection import GROUPS as CHANGE_GROUPS, LABELS as CORE_LABELS, valid_source
from .integrations.duty import CST, handover_duty
from .integrations.handover_info import INFO_LABELS, validate_info
from .integrations.rights import validate_rights
from .integrations.sso_cache import GLOBAL_TGC_CACHE
from .integrations.supplemental import LABELS as EXTRA_LABELS, demo_supplemental, validate_batch, validate_online


def _parse_iso(value):
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        dt = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        return dt.replace(tzinfo=CST) if dt.tzinfo is None else dt.astimezone(CST)
    except ValueError:
        return None


class AnalyticsService:
    """Shift handover KPI metrics, compliance audit export, and adapter self-checks."""

    def __init__(self, handover_service):
        self.service = handover_service
        self.store = handover_service.store

    def summary(self, days=30):
        days = max(1, min(365, int(days)))
        now_dt = datetime.now(CST)
        cutoff = (now_dt.date() - timedelta(days=days - 1)).isoformat()

        with self.store.connection() as connection:
            handover_rows = connection.execute(
                "SELECT id,handover_date,handover,phase,created_at,updated_at,body FROM handovers "
                "WHERE deleted_at IS NULL AND handover_date>=? ORDER BY handover_date ASC, created_at ASC",
                (cutoff,),
            ).fetchall()
            reminder_rows = connection.execute(
                "SELECT handover_id,sent_count,state,started_at FROM reminder_schedules"
            ).fetchall()
            issue_stats = connection.execute(
                "SELECT COUNT(*) AS total, "
                "SUM(CASE WHEN status='open' THEN 1 ELSE 0 END) AS open_count, "
                "SUM(CASE WHEN status='closed' THEN 1 ELSE 0 END) AS closed_count, "
                "SUM(CASE WHEN status='open' AND show_in_handover=1 THEN 1 ELSE 0 END) AS handover_open, "
                "SUM(CASE WHEN wiki_rejected=1 AND status='open' THEN 1 ELSE 0 END) AS wiki_rejected "
                "FROM handover_issues WHERE runtime_mode=?",
                (self.service.runtime_mode,),
            ).fetchone()
            control_rows = connection.execute(
                "SELECT kind,status,expected_restore_at FROM operational_controls WHERE runtime_mode=? AND kind='silence'",
                (self.service.runtime_mode,),
            ).fetchall()
            audit_rows = connection.execute(
                "SELECT id,at,action,entity_type,entity_id,actor,summary FROM audit_trail ORDER BY id DESC LIMIT 30"
            ).fetchall()

        reminders_by_handover = defaultdict(int)
        for row in reminder_rows:
            reminders_by_handover[row["handover_id"]] += row["sent_count"] or 0

        total_handovers = 0
        confirmed_count = 0
        punctual_count = 0
        confirm_minutes = []
        reminder_distribution = Counter()
        abnormal_systems = Counter()
        change_auto_total = 0
        change_manual_total = 0
        change_total = 0
        daily_map = defaultdict(lambda: {"date": "", "handovers": 0, "confirmed": 0, "alerts": 0, "inspections": 0, "changes": 0, "auto_changes": 0})

        for row in handover_rows:
            record = json.loads(row["body"])
            if record.get("runtime_mode", "demo") != self.service.runtime_mode:
                continue
            total_handovers += 1
            day = row["handover_date"]
            bucket = daily_map[day]
            bucket["date"] = day
            bucket["handovers"] += 1

            is_confirmed = row["phase"] in ("CONFIRMED", "CONFIRMED_WITH_NOTE")
            if is_confirmed:
                confirmed_count += 1
                bucket["confirmed"] += 1
                created_dt = _parse_iso(record.get("created_at"))
                confirmed_dt = _parse_iso(record.get("confirmed_at"))
                if created_dt and confirmed_dt and confirmed_dt >= created_dt:
                    mins = round((confirmed_dt - created_dt).total_seconds() / 60.0, 1)
                    confirm_minutes.append(mins)
                    if mins <= 30:
                        punctual_count += 1

            sent_rem = reminders_by_handover.get(row["id"], 0)
            rem_label = "0 次" if sent_rem == 0 else "1 次" if sent_rem == 1 else "2 次" if sent_rem == 2 else "3+ 次"
            reminder_distribution[rem_label] += 1

            raw = record.get("snapshot", {}).get("raw", {})
            inspections = raw.get("inspection") if isinstance(raw.get("inspection"), list) else []
            alerts = raw.get("alerts") if isinstance(raw.get("alerts"), list) else []
            bucket["inspections"] += len(inspections)
            bucket["alerts"] += len(alerts)

            for item in inspections:
                sys_name = str(item.get("system") or "未提供").strip()
                abnormal_systems[sys_name] += 1
            for item in alerts:
                if str(item.get("status") or "").strip() not in ("已关闭", "已完成"):
                    sys_name = str(item.get("sproject") or "未提供").strip()
                    abnormal_systems[sys_name] += 1
            batch = record.get("snapshot", {}).get("supplemental", {}).get("batch", {})
            if batch.get("status") == "ok" and isinstance(batch.get("data"), list):
                for b_row in batch["data"]:
                    if b_row.get("is_abnormal") is True:
                        abnormal_systems[str(b_row.get("system") or "未提供").strip()] += 1

            changes = raw.get("changes")
            if isinstance(changes, dict):
                for group_key, _ in CHANGE_GROUPS:
                    for c_row in changes.get(group_key, []) or []:
                        change_total += 1
                        bucket["changes"] += 1
                        mode = change_execution_mode(c_row)
                        if mode == "AUTO":
                            change_auto_total += 1
                            bucket["auto_changes"] += 1
                        elif mode == "MANUAL":
                            change_manual_total += 1

        active_silences = overdue_silences = 0
        for row in control_rows:
            if row["status"] != "active":
                continue
            exp = _parse_iso(row["expected_restore_at"])
            is_overdue = exp is not None and exp < now_dt
            active_silences += 1
            overdue_silences += int(is_overdue)

        avg_confirm = round(sum(confirm_minutes) / len(confirm_minutes), 1) if confirm_minutes else None
        punctuality_rate = round(100.0 * punctual_count / len(confirm_minutes), 1) if confirm_minutes else None
        auto_rate = round(100.0 * change_auto_total / change_total, 1) if change_total else None
        top_systems = [{"system": name, "count": count} for name, count in abnormal_systems.most_common(6)]

        return {
            "window_days": days,
            "cutoff_date": cutoff,
            "generated_at": domain.now(),
            "runtime_mode": self.service.runtime_mode,
            "kpi": {
                "total_handovers": total_handovers,
                "confirmed_handovers": confirmed_count,
                "completion_rate": round(100.0 * confirmed_count / total_handovers, 1) if total_handovers else None,
                "punctuality_rate": punctuality_rate,
                "avg_confirm_minutes": avg_confirm,
                "change_total": change_total,
                "change_auto_rate": auto_rate,
                "change_auto_count": change_auto_total,
                "change_manual_count": change_manual_total,
                "active_silences": active_silences,
                "overdue_silences": overdue_silences,
                "issues_total": issue_stats["total"] or 0,
                "issues_open": issue_stats["open_count"] or 0,
                "issues_closed": issue_stats["closed_count"] or 0,
                "issues_handover_open": issue_stats["handover_open"] or 0,
                "issues_wiki_rejected": issue_stats["wiki_rejected"] or 0,
            },
            "top_abnormal_systems": top_systems,
            "reminder_distribution": [
                {"label": label, "count": reminder_distribution.get(label, 0)}
                for label in ("0 次", "1 次", "2 次", "3+ 次")
            ],
            "daily_trend": [daily_map[day] for day in sorted(daily_map)[-14:]],
            "recent_audit": [dict(row) for row in audit_rows],
        }

    def audit_export(self, days=30):
        days = max(1, min(365, int(days)))
        cutoff = (datetime.now(CST).date() - timedelta(days=days - 1)).isoformat()
        with self.store.connection() as connection:
            handovers = [
                {
                    "id": row["id"], "handover_date": row["handover_date"], "handover": row["handover"],
                    "phase": row["phase"], "revision": row["revision"], "version": row["version"],
                    "created_at": row["created_at"], "updated_at": row["updated_at"], "deleted_at": row["deleted_at"],
                }
                for row in connection.execute(
                    "SELECT id,handover_date,handover,phase,revision,version,created_at,updated_at,deleted_at "
                    "FROM handovers WHERE handover_date>=? ORDER BY handover_date DESC, created_at DESC",
                    (cutoff,),
                )
            ]
            deliveries = [
                dict(row) for row in connection.execute(
                    "SELECT task_id,handover_id,revision,stage,kind,status,attempts,group_id,error,created_at,updated_at "
                    "FROM deliveries WHERE substr(created_at,1,10)>=? ORDER BY created_at DESC",
                    (cutoff,),
                )
            ]
            audit_trail = [
                dict(row) for row in connection.execute(
                    "SELECT id,at,action,entity_type,entity_id,actor,summary,metadata "
                    "FROM audit_trail WHERE substr(at,1,10)>=? ORDER BY id DESC LIMIT 2000",
                    (cutoff,),
                )
            ]
            controls = [
                dict(row) for row in connection.execute(
                    "SELECT * FROM operational_controls WHERE runtime_mode=? ORDER BY created_at DESC",
                    (self.service.runtime_mode,),
                )
            ]
            changes = [
                dict(row) for row in connection.execute(
                    "SELECT order_id,stage,current_step_note,not_started_reason,next_shift_action,"
                    "rollback_ready,updated_by,updated_at FROM change_progress ORDER BY updated_at DESC"
                )
            ]
        return {
            "export_version": "ops-handover-audit-v5.2",
            "exported_at": domain.now(),
            "runtime_mode": self.service.runtime_mode,
            "window_days": days,
            "cutoff_date": cutoff,
            "handovers": handovers,
            "deliveries": deliveries,
            "operational_controls": controls,
            "change_progress": changes,
            "audit_trail": audit_trail,
        }

    def self_check(self):
        """Read-only diagnostics probe across DB, workers, AI gateway config, TGC cache, and adapters."""
        now_dt = datetime.now(CST)
        day = now_dt.date()
        handover = "morning" if now_dt.hour < 15 else "evening"
        mode = self.service.runtime_mode

        db_started = monotonic()
        with self.store.connection() as connection:
            journal = connection.execute("PRAGMA journal_mode").fetchone()[0]
            user_ver = connection.execute("PRAGMA user_version").fetchone()[0]
            integrity = connection.execute("PRAGMA quick_check").fetchone()[0]
            rem_worker = self.service.reminders.worker_status(connection)
            col_worker = self.service.auto_collection.worker_status(connection)
        db_elapsed = round((monotonic() - db_started) * 1000)
        db_size_kb = round(self.store.path.stat().st_size / 1024.0, 1) if self.store.path.exists() else 0

        adapters = []

        def probe(key, label, fn):
            started = monotonic()
            try:
                count = fn()
                status = "ok"
                detail = "连通正常（返回 {} 条/组）".format(count) if count is not None else "连通正常"
            except IntegrationNotConfigured:
                status, detail = "unconfigured", "接口未接入（保留默认占位）"
            except IntegrationNoData:
                status, detail = "no_data", "接口连通但当前无可用数据"
            except Exception as err:
                status, detail = "error", "探测异常（{}）".format(type(err).__name__)
            adapters.append({
                "key": key, "label": label, "status": status, "detail": detail,
                "elapsed_ms": round((monotonic() - started) * 1000),
            })

        probe("duty", CORE_LABELS["duty"], lambda: len(
            handover_duty(self.service.duty_provider, handover, day, "sample")["outgoing"]["members"]
        ))
        for key in ("inspection", "alerts", "changes", "todos"):
            def _run_core(k=key):
                val = self.service.collector.collect(k, day, handover, "sample")
                if val is None:
                    raise IntegrationNoData("empty")
                if not valid_source(k, val):
                    raise ValueError("invalid")
                if k == "changes" and isinstance(val, dict):
                    return sum(len(val.get(g, [])) for g, _ in CHANGE_GROUPS)
                return len(val)
            probe(key, CORE_LABELS[key], _run_core)

        def _probe_supp(key, validator):
            if mode == "demo":
                data = demo_supplemental(handover).get(key, {}).get("data")
                return len(data) if isinstance(data, list) else len(data.get("orders", [])) if isinstance(data, dict) else 0
            fn = getattr(site_adapters, "collect_" + key, None)
            if not callable(fn):
                raise IntegrationNotConfigured("missing")
            val = validator(fn(day, handover))
            return len(val) if isinstance(val, list) else len(val.get("orders", [])) if isinstance(val, dict) else 1

        probe("online", EXTRA_LABELS["online"], lambda: _probe_supp("online", validate_online))
        probe("batch", EXTRA_LABELS["batch"], lambda: _probe_supp("batch", validate_batch))
        probe("maintenance", INFO_LABELS["maintenance"], lambda: _probe_supp("maintenance", lambda v: validate_info("maintenance", v)))
        probe("alert_events", INFO_LABELS["alert_events"], lambda: _probe_supp("alert_events", lambda v: validate_info("alert_events", v)))
        probe("rights", EXTRA_LABELS["rights"], lambda: _probe_supp("rights", validate_rights))

        push = self.service.push_settings()
        ai_pub = self.service.ai_settings.public_settings()
        ai_configured = bool(ai_pub["configured"])

        return {
            "checked_at": domain.now(),
            "runtime_mode": mode,
            "probe_scope": {"date": day.isoformat(), "handover": handover},
            "database": {
                "status": "ok" if integrity == "ok" else "error",
                "journal_mode": journal,
                "schema_version": user_ver,
                "size_kb": db_size_kb,
                "elapsed_ms": db_elapsed,
            },
            "workers": {
                "reminder": rem_worker,
                "collection": col_worker,
            },
            "sso_tgc_cache": GLOBAL_TGC_CACHE.stats(),
            "push": {
                "mode": push["push_mode"],
                "group_id": push["group_id"],
                "verifier_configured": bool(getattr(site_config, "ROBOT_RESPONSE_VERIFIER_CONFIGURED", False)),
            },
            "ai_assistant": {
                "configured": ai_configured,
                "model": ai_pub["model"] if ai_configured else "",
                "source": ai_pub["source"],
                "api_key_configured": ai_pub["api_key_configured"],
            },
            "adapters": adapters,
        }
