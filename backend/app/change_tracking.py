"""变更与发布按 9 大核心系统分类统计、步骤/原子级执行进度、未开始原因与告警时空关联。"""
from datetime import datetime
import json
import re

from . import domain
from .changes import execution_mode as change_execution_mode
from .errors import DomainError
from .integrations.duty import CST
from .store import encode

# 核心 9 套业务系统（严格按运维交接顺序展示）
CORE_CHANGE_SYSTEMS = ("PAY", "ACT", "AUTH", "DASP", "DPS", "LMP", "CIMS", "BPC", "DSI")

_SYSTEM_ALIASES = {
    "pay": "PAY", "payment": "PAY", "支付": "PAY", "支付系统": "PAY",
    "act": "ACT", "account": "ACT", "账务": "ACT", "账务系统": "ACT", "账户": "ACT",
    "auth": "AUTH", "鉴权": "AUTH", "用户鉴权": "AUTH", "认证": "AUTH", "用户系统": "AUTH",
    "dasp": "DASP", "分析": "DASP", "分析系统": "DASP", "数据平台": "DASP",
    "dps": "DPS", "任务": "DPS", "任务系统": "DPS", "调度": "DPS",
    "lmp": "LMP", "订单": "LMP", "订单系统": "LMP", "营销": "LMP",
    "cims": "CIMS", "库存": "CIMS", "库存系统": "CIMS", "客户": "CIMS",
    "bpc": "BPC", "文件": "BPC", "文件系统": "BPC", "批处理": "BPC",
    "dsi": "DSI", "搜索": "DSI", "搜索系统": "DSI", "数据服务": "DSI",
}

CHANGE_STAGES = (
    ("not_started", "未开始", 0),
    ("preparing", "准备检查", 20),
    ("executing", "变更执行", 55),
    ("verifying", "业务验证", 80),
    ("observing", "观察收口", 92),
    ("completed", "已完成", 100),
    ("rolled_back", "已回滚", 100),
    ("delayed", "已延期/取消", 0),
)
STAGE_META = {key: {"key": key, "label": label, "percent": pct} for key, label, pct in CHANGE_STAGES}
VALID_STAGES = tuple(STAGE_META)

NOT_STARTED_REASONS = (
    "未到计划窗口",
    "待审批/预审",
    "等待前置批次",
    "等待关联变更",
    "业务方暂缓",
    "已延期未启动",
)

IMPACT_FILTERS = (
    "",
    "any_special",
    "key_org",
    "head_office",
    "nucc",
    "unionpay",
    "db_ddl",
    "big_table_ddl",
    "high_privilege",
)

_HEAD_OFFICE_KEYWORDS = ("总行", "全行", "总行联动", "总行协同", "总行下发", "人行总行", "head_office", "headoffice")
_NUCC_KEYWORDS = ("网联", "网联清算", "nucc", "epcc", "网联通")
_UNIONPAY_KEYWORDS = ("银联", "中国银联", "unionpay", "银联通道", "银联跨行", "云闪付")
_BIG_TABLE_DDL_KEYWORDS = (
    "大表", "ddl", "alter table", "在线改表", "在线重建", "重建索引", "创建索引",
    "复合索引", "加索引", "删索引", "新增字段", "修改字段", "表结构", "分区",
    "分表", "drop table", "truncate", "pt-osc", "gh-ost", "表空间", "宽表",
)
_DB_GENERAL_KEYWORDS = (
    "数据库", "mysql", "oracle", "oceanbase", "tdsql", "goldendb", "postgresql",
    "gaussdb", "db脚本", "存储过程", "主备库", "备库", "刷数", "订正数据", "dba",
)
_HIGH_PRIVILEGE_KEYWORDS = (
    "高权", "特权", "高危权限", "dba权限", "root权限", "sudo", "生产直连",
    "写权限", "提权", "权限申请", "临时授权", "堡垒机高权", "高权工单",
)


def _truthy_flag(row, keys):
    for key in keys:
        if key not in row:
            continue
        val = row.get(key)
        if isinstance(val, bool):
            if val:
                return True
        elif isinstance(val, (int, float)) and val > 0:
            return True
        elif isinstance(val, str) and val.strip().casefold() in ("1", "true", "yes", "y", "是", "有"):
            return True
    return False


def _collect_change_text(row, steps):
    parts = []
    for field in (
        "title", "changeTitle", "orderTitle", "description", "changeContent",
        "impactScope", "scope", "org", "orgScope", "branch", "channel",
        "ddlDetail", "ddlTables", "dbName", "sqlScript", "remark", "note",
    ):
        val = row.get(field)
        if isinstance(val, str) and val.strip():
            parts.append(val.strip())
    for list_field in ("tags", "labels", "orgs", "channels", "impactTags"):
        val = row.get(list_field)
        if isinstance(val, list):
            parts.extend(str(x) for x in val if x)
        elif isinstance(val, str) and val.strip():
            parts.append(val.strip())
    for step in (steps or []):
        if isinstance(step, dict):
            parts.append(str(step.get("name") or ""))
            parts.append(str(step.get("note") or ""))
    return " ".join(parts)


def _contains_any(text_lower, keywords):
    for kw in keywords:
        if kw.isascii():
            if re.search(r"(?<![a-z0-9_])" + re.escape(kw) + r"(?![a-z0-9_])", text_lower):
                return True
        elif kw in text_lower:
            return True
    return False


def _extract_privilege_orders(row, text, rights_data):
    found = []
    for field in ("privilegeOrderId", "rightsOrderId", "dbAuthOrder", "privilege_order_id"):
        val = str(row.get(field) or "").strip()
        if val and val not in found:
            found.append(val)
    for list_field in ("rightsOrders", "privilegeOrderIds"):
        val = row.get(list_field)
        if isinstance(val, list):
            for item in val:
                s = str(item or "").strip()
                if s and s not in found:
                    found.append(s)
    rights_orders = (rights_data or {}).get("orders") if isinstance(rights_data, dict) else []
    if isinstance(rights_orders, list) and text:
        for order_no in rights_orders:
            s = str(order_no or "").strip()
            if s and s in text and s not in found:
                found.append(s)
    return found


def _parse_impact_override(override):
    if not override or not override.get("impact_tags_json"):
        return {}
    try:
        parsed = json.loads(override["impact_tags_json"])
        return parsed if isinstance(parsed, dict) else {}
    except (ValueError, TypeError):
        return {}


def _detect_impacts(row, steps, core_system, override_impacts=None, rights_data=None):
    override_impacts = override_impacts or {}
    text = _collect_change_text(row, steps)
    text_lower = text.casefold()

    auto_head_office = (
        _truthy_flag(row, ("involvesHeadOffice", "isHeadOffice", "headOffice", "involves_head_office", "affectHeadOffice"))
        or _contains_any(text_lower, _HEAD_OFFICE_KEYWORDS)
    )
    auto_nucc = (
        _truthy_flag(row, ("involvesNucc", "isNucc", "nucc", "involves_nucc", "affectNucc", "wanglian"))
        or _contains_any(text_lower, _NUCC_KEYWORDS)
    )
    auto_unionpay = (
        _truthy_flag(row, ("involvesUnionpay", "isUnionpay", "unionpay", "involves_unionpay", "affectUnionpay", "yinlian"))
        or _contains_any(text_lower, _UNIONPAY_KEYWORDS)
    )
    auto_big_ddl = (
        _truthy_flag(row, ("isBigTableDdl", "bigTableDdl", "hasDdl", "dbDdl", "involvesDdl"))
        or bool(str(row.get("ddlDetail") or row.get("ddlTables") or "").strip())
        or _contains_any(text_lower, _BIG_TABLE_DDL_KEYWORDS)
    )
    auto_db = (
        auto_big_ddl
        or _truthy_flag(row, ("involvesDb", "dbChange", "involves_db_ddl"))
        or bool(str(row.get("dbName") or row.get("sqlScript") or "").strip())
        or _contains_any(text_lower, _DB_GENERAL_KEYWORDS)
    )

    priv_orders = _extract_privilege_orders(row, text, rights_data)
    manual_priv_id = str(override_impacts.get("privilege_order_id") or "").strip()
    if manual_priv_id and manual_priv_id not in priv_orders:
        priv_orders.append(manual_priv_id)
    auto_high_priv = (
        _truthy_flag(row, ("involvesHighPrivilege", "hasHighPrivilege", "needHighPrivilege", "highPrivilege", "involves_high_privilege"))
        or bool(priv_orders)
        or _contains_any(text_lower, _HIGH_PRIVILEGE_KEYWORDS)
    )

    def _resolve(key, auto_val):
        if key in override_impacts and isinstance(override_impacts[key], bool):
            return override_impacts[key]
        return bool(auto_val)

    involves_head_office = _resolve("involves_head_office", auto_head_office)
    involves_nucc = _resolve("involves_nucc", auto_nucc)
    involves_unionpay = _resolve("involves_unionpay", auto_unionpay)
    is_big_table_ddl = _resolve("is_big_table_ddl", auto_big_ddl)
    involves_db_ddl = _resolve("involves_db_ddl", auto_db) or is_big_table_ddl
    involves_high_privilege = _resolve("involves_high_privilege", auto_high_priv)

    key_orgs = []
    if involves_head_office:
        key_orgs.append("总行")
    if involves_nucc:
        key_orgs.append("网联")
    if involves_unionpay:
        key_orgs.append("银联")
    involves_key_org = bool(key_orgs)

    ddl_detail = str(override_impacts.get("ddl_detail") or row.get("ddlDetail") or row.get("ddlTables") or "").strip()[:200]
    impact_note = str(override_impacts.get("impact_note") or "").strip()[:300]

    rights_systems = (rights_data or {}).get("systems") if isinstance(rights_data, dict) else {}
    system_rights_count = 0
    if isinstance(rights_systems, dict) and core_system:
        for sys_k, cnt in rights_systems.items():
            if normalize_change_system(sys_k) == core_system and isinstance(cnt, int) and cnt > 0:
                system_rights_count += cnt

    impact_badges = []
    if involves_head_office:
        impact_badges.append({"key": "head_office", "label": "涉及总行", "short": "总行", "tone": "org-hq", "detail": "涉及总行协同/联动"})
    if involves_nucc:
        impact_badges.append({"key": "nucc", "label": "涉及网联", "short": "网联", "tone": "org-nucc", "detail": "涉及网联渠道/清算"})
    if involves_unionpay:
        impact_badges.append({"key": "unionpay", "label": "涉及银联", "short": "银联", "tone": "org-cup", "detail": "涉及银联通道/跨行"})
    if involves_db_ddl:
        impact_badges.append({
            "key": "db_ddl",
            "label": "大表DDL" if is_big_table_ddl else "涉及数据库",
            "short": "大表DDL" if is_big_table_ddl else "数据库",
            "tone": "db-ddl" if is_big_table_ddl else "db-normal",
            "detail": ddl_detail or ("涉及数据库大表结构/索引 DDL 变更" if is_big_table_ddl else "涉及数据库操作"),
        })
    if involves_high_privilege:
        impact_badges.append({
            "key": "high_privilege",
            "label": "涉及高权申请",
            "short": "高权",
            "tone": "high-priv",
            "detail": ("关联高权单：" + "、".join(priv_orders)) if priv_orders else "需高权审批/特权操作",
        })

    return {
        "involves_head_office": involves_head_office,
        "involves_nucc": involves_nucc,
        "involves_unionpay": involves_unionpay,
        "involves_key_org": involves_key_org,
        "key_orgs": key_orgs,
        "involves_db_ddl": involves_db_ddl,
        "is_big_table_ddl": is_big_table_ddl,
        "ddl_detail": ddl_detail,
        "involves_high_privilege": involves_high_privilege,
        "privilege_order_ids": priv_orders,
        "system_rights_count": system_rights_count,
        "impact_note": impact_note,
        "impact_badges": impact_badges,
        "has_special_impact": bool(impact_badges),
        "impact_manual": bool(override_impacts),
    }


def matches_impact_filter(row, impact_filter):
    if not impact_filter:
        return True
    if impact_filter == "any_special":
        return bool(row.get("has_special_impact"))
    if impact_filter == "key_org":
        return bool(row.get("involves_key_org"))
    if impact_filter == "head_office":
        return bool(row.get("involves_head_office"))
    if impact_filter == "nucc":
        return bool(row.get("involves_nucc"))
    if impact_filter == "unionpay":
        return bool(row.get("involves_unionpay"))
    if impact_filter == "db_ddl":
        return bool(row.get("involves_db_ddl"))
    if impact_filter == "big_table_ddl":
        return bool(row.get("is_big_table_ddl"))
    if impact_filter == "high_privilege":
        return bool(row.get("involves_high_privilege"))
    return True


def normalize_change_system(value):
    """Map raw system name/code to one of the 9 core systems (PAY..DSI), or return cleaned original name."""
    raw = str(value or "").strip()
    if not raw:
        return "OTHER"
    upper = raw.upper()
    if upper in CORE_CHANGE_SYSTEMS:
        return upper
    low = raw.casefold()
    if low in _SYSTEM_ALIASES:
        return _SYSTEM_ALIASES[low]
    for code in CORE_CHANGE_SYSTEMS:
        if upper.startswith(code + "-") or upper.startswith(code + "_") or upper.startswith(code + " "):
            return code
    for alias, code in _SYSTEM_ALIASES.items():
        if len(alias) >= 2 and alias in low:
            return code
    return upper


def classify_order_category(row):
    """Classify an order as 'release' (发布) or 'change' (变更)."""
    for field in ("orderType", "changeType", "category", "type", "orderCategory"):
        val = str(row.get(field) or "").strip()
        if not val:
            continue
        low = val.casefold()
        if low in ("release", "publish", "deploy", "app_release") or any(w in val for w in ("发布", "发版", "上线")):
            return "release"
        if low in ("change", "chg", "ops_change") or "变更" in val:
            return "change"
    oid = str(row.get("orderId") or "").strip().upper()
    title = str(row.get("title") or row.get("changeTitle") or row.get("orderTitle") or "").strip()
    if oid.startswith(("REL", "PUB", "FB")) or any(w in title for w in ("发布", "发版", "上线", "版本升级")):
        return "release"
    return "change"


def _int_or_none(val):
    if isinstance(val, bool) or val is None:
        return None
    if isinstance(val, int) and val >= 0:
        return val
    if isinstance(val, str) and val.strip().isdigit():
        return int(val.strip())
    return None


def _extract_atom_counts(row, steps):
    """Count atomic tasks (done/running/pending/failed/total) from explicit atom fields or normalized steps."""
    atom_total = _int_or_none(row.get("atomTotal"))
    atom_done = _int_or_none(row.get("atomDone"))
    atom_pending = _int_or_none(row.get("atomPending"))
    atom_running = _int_or_none(row.get("atomRunning"))
    atom_failed = _int_or_none(row.get("atomFailed"))
    if atom_total is not None or atom_done is not None or atom_pending is not None:
        done = atom_done or 0
        running = atom_running or 0
        failed = atom_failed or 0
        pending = atom_pending if atom_pending is not None else max(0, (atom_total or 0) - done - running - failed)
        total = atom_total if atom_total is not None else (done + running + pending + failed)
        return total, done, running, pending, failed

    atoms_source = _normalize_steps(row.get("atoms")) if isinstance(row.get("atoms"), list) else steps
    total = len(atoms_source)
    done = sum(s["status"] in ("done", "skipped") for s in atoms_source)
    running = sum(s["status"] == "running" for s in atoms_source)
    failed = sum(s["status"] == "failed" for s in atoms_source)
    pending = sum(s["status"] == "pending" for s in atoms_source)
    return total, done, running, pending, failed


def _parse_time(value):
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


def _infer_stage_from_group(row):
    group_key = row.get("group_key") or ""
    status_text = str(row.get("orderStatus") or row.get("status") or "").strip()
    if any(word in status_text for word in ("回滚", "失败")):
        return "rolled_back"
    if any(word in status_text for word in ("取消", "延期", "撤销")):
        return "delayed"
    if group_key == "finishedList" or any(word in status_text for word in ("完成", "结束", "关闭")):
        return "completed"
    if group_key == "doingList" or any(word in status_text for word in ("实施中", "执行中", "进行中", "验证", "观察")):
        if "验证" in status_text:
            return "verifying"
        if "观察" in status_text:
            return "observing"
        return "executing"
    return "not_started"


def _infer_not_started_reason(row, is_overdue_start):
    group_key = row.get("group_key") or ""
    status_text = str(row.get("orderStatus") or row.get("status") or "").strip()
    if is_overdue_start:
        return "已延期未启动"
    if group_key == "preAuditList" or any(word in status_text for word in ("预审", "审批")):
        return "待审批/预审"
    if row.get("plannedStartTime"):
        return "未到计划窗口"
    return "待启动（未提供计划窗）"


def _normalize_steps(raw_steps):
    if not isinstance(raw_steps, list):
        return []
    result = []
    for index, step in enumerate(raw_steps, 1):
        if not isinstance(step, dict):
            continue
        status = str(step.get("status") or "pending").strip().lower()
        if status not in ("done", "running", "failed", "pending", "skipped"):
            status = "pending"
        result.append({
            "seq": step.get("seq") or index,
            "name": str(step.get("name") or "步骤 {}".format(index)).strip()[:120],
            "status": status,
            "mode": str(step.get("mode") or "").strip().upper(),
            "executor": str(step.get("executor") or "").strip()[:60],
            "startTime": step.get("startTime") or "",
            "endTime": step.get("endTime") or "",
            "note": str(step.get("note") or "").strip()[:300],
        })
    return result


def enrich_change_row(row, override=None, *, now_dt=None, alerts=None, alert_events=None, rights_data=None):
    """Enrich a single change dict with step progress, risk flags, and alert correlations."""
    now_dt = now_dt or datetime.now(CST)
    override = override or {}
    upstream_steps = _normalize_steps(row.get("steps"))
    override_steps = _normalize_steps(json.loads(override["steps_json"])) if override.get("steps_json") else []
    steps = override_steps or upstream_steps

    stage = override.get("stage") if override.get("stage") in STAGE_META else None
    step_failed = any(step["status"] == "failed" for step in steps)
    running_step = next((step for step in steps if step["status"] == "running"), None)
    done_steps = sum(step["status"] in ("done", "skipped") for step in steps)

    if stage is None:
        if steps:
            if step_failed:
                stage = "executing"
            elif done_steps == len(steps):
                stage = "completed"
            elif running_step or done_steps > 0:
                stage = "executing"
            else:
                stage = "not_started"
        else:
            stage = _infer_stage_from_group(row)

    planned_start = _parse_time(row.get("plannedStartTime"))
    begin_dt = _parse_time(row.get("beginTime"))
    end_dt = _parse_time(row.get("endTime"))

    elapsed_minutes = None
    if row.get("actualCostTime") is not None and isinstance(row.get("actualCostTime"), (int, float)):
        elapsed_minutes = int(row["actualCostTime"])
    elif begin_dt is not None:
        ref = end_dt or now_dt
        elapsed_minutes = max(0, int((ref - begin_dt).total_seconds() // 60))

    total_cost = row.get("total_cost")
    is_overtime = bool(
        stage in ("preparing", "executing", "verifying", "observing")
        and isinstance(total_cost, (int, float))
        and total_cost > 0
        and elapsed_minutes is not None
        and elapsed_minutes > total_cost
    )
    is_overdue_start = bool(
        stage == "not_started"
        and planned_start is not None
        and planned_start < now_dt
        and row.get("group_key") != "elseList"
    )

    if steps:
        progress_percent = round(done_steps * 100 / len(steps))
        if running_step:
            current_step_summary = "第 {}/{} 步：{}（执行中）".format(running_step["seq"], len(steps), running_step["name"])
        elif step_failed:
            failed = next(step for step in steps if step["status"] == "failed")
            current_step_summary = "第 {}/{} 步：{}（执行失败）".format(failed["seq"], len(steps), failed["name"])
        elif done_steps == len(steps):
            current_step_summary = "全部 {} 步已完成".format(len(steps))
        elif done_steps > 0:
            next_step = next((step for step in steps if step["status"] == "pending"), steps[-1])
            current_step_summary = "已完成 {}/{} 步 · 下一步：{}".format(done_steps, len(steps), next_step["name"])
        else:
            current_step_summary = "共 {} 步 · 尚未开始".format(len(steps))
    else:
        progress_percent = STAGE_META[stage]["percent"]
        current_step_summary = override.get("current_step_note") or STAGE_META[stage]["label"]

    if override.get("current_step_note") and steps:
        current_step_summary = current_step_summary + " · " + override["current_step_note"]

    not_started_reason = ""
    if stage in ("not_started", "delayed"):
        not_started_reason = override.get("not_started_reason") or _infer_not_started_reason(row, is_overdue_start)

    risk_flags = []
    if step_failed:
        risk_flags.append("步骤失败")
    if stage == "rolled_back":
        risk_flags.append("已回滚")
    if is_overdue_start:
        risk_flags.append("延期未启")
    if is_overtime:
        risk_flags.append("执行超时")
    if row.get("mode") == "MANUAL" and stage not in ("completed", "delayed"):
        risk_flags.append("手动变更")

    if step_failed or stage == "rolled_back" or is_overdue_start or is_overtime:
        execution_bucket = "risk_blocked"
    elif stage in ("preparing", "executing", "verifying", "observing"):
        execution_bucket = "in_progress"
    elif stage == "not_started":
        execution_bucket = "not_started"
    else:
        execution_bucket = "finished"

    # Spatiotemporal correlation with current shift alerts & production events (B5)
    correlated = []
    sys_name = str(row.get("system") or "").strip().casefold()
    if sys_name:
        for alert in (alerts or []):
            project = str(alert.get("sproject") or "").strip().casefold()
            if project and (project == sys_name or project in sys_name or sys_name in project):
                correlated.append({
                    "kind": "alert",
                    "key": alert.get("alertKey") or "告警",
                    "title": alert.get("summary") or alert.get("sproject") or "",
                    "status": alert.get("status") or "",
                    "time": alert.get("createTime") or "",
                })
        for event in (alert_events or []):
            project = str(event.get("sprojectKey") or "").strip().casefold()
            if project and (project == sys_name or project in sys_name or sys_name in project):
                correlated.append({
                    "kind": "event",
                    "key": event.get("jiraKey") or "生产事件",
                    "title": event.get("summary") or event.get("description") or "",
                    "status": event.get("status") or "",
                    "time": event.get("startTime") or "",
                })

    core_system = normalize_change_system(row.get("system"))
    order_category = classify_order_category(row)
    order_category_label = "发布" if order_category == "release" else "变更"
    atom_total, atom_done, atom_running, atom_pending, atom_failed = _extract_atom_counts(row, steps)
    atom_percent = round(atom_done * 100 / atom_total) if atom_total else (100 if stage == "completed" else 0)
    impacts = _detect_impacts(row, steps, core_system, _parse_impact_override(override), rights_data=rights_data)

    return {
        **row,
        **impacts,
        "core_system": core_system,
        "order_category": order_category,
        "order_category_label": order_category_label,
        "atom_total": atom_total,
        "atom_done": atom_done,
        "atom_running": atom_running,
        "atom_pending": atom_pending,
        "atom_failed": atom_failed,
        "atom_percent": atom_percent,
        "progress_stage": stage,
        "progress_stage_label": STAGE_META[stage]["label"],
        "progress_percent": progress_percent,
        "current_step_summary": current_step_summary,
        "steps": steps,
        "step_done_count": done_steps,
        "step_total_count": len(steps),
        "step_failed": step_failed,
        "not_started_reason": not_started_reason,
        "next_shift_action": override.get("next_shift_action", ""),
        "rollback_ready": bool(override.get("rollback_ready", False)),
        "progress_updated_by": override.get("updated_by", ""),
        "progress_updated_at": override.get("updated_at", ""),
        "progress_manual": bool(override),
        "elapsed_minutes": elapsed_minutes,
        "is_overdue_start": is_overdue_start,
        "is_overtime": is_overtime,
        "risk_flags": risk_flags,
        "execution_bucket": execution_bucket,
        "correlated_incidents": correlated[:5],
        "correlated_count": len(correlated),
    }


def _build_system_stats(system_code, rows):
    total_orders = len(rows)
    change_count = sum(1 for r in rows if r.get("order_category") != "release")
    release_count = sum(1 for r in rows if r.get("order_category") == "release")
    completed_count = sum(1 for r in rows if r.get("progress_stage") == "completed")
    in_progress_count = sum(1 for r in rows if r.get("progress_stage") in ("preparing", "executing", "verifying", "observing"))
    not_started_count = sum(1 for r in rows if r.get("progress_stage") in ("not_started", "delayed"))
    rolled_back_count = sum(1 for r in rows if r.get("progress_stage") == "rolled_back")
    unfinished_count = total_orders - completed_count
    risk_blocked_count = sum(1 for r in rows if r.get("execution_bucket") == "risk_blocked")

    auto_count = sum(1 for r in rows if change_execution_mode(r) == "AUTO")
    manual_count = sum(1 for r in rows if change_execution_mode(r) == "MANUAL")
    unknown_mode_count = total_orders - auto_count - manual_count
    auto_percent = round(auto_count * 100 / total_orders) if total_orders else 0

    atom_total = sum(int(r.get("atom_total") or 0) for r in rows)
    atom_done = sum(int(r.get("atom_done") or 0) for r in rows)
    atom_running = sum(int(r.get("atom_running") or 0) for r in rows)
    atom_pending = sum(int(r.get("atom_pending") or 0) for r in rows)
    atom_failed = sum(int(r.get("atom_failed") or 0) for r in rows)
    atom_percent = round(atom_done * 100 / atom_total) if atom_total else (100 if total_orders and completed_count == total_orders else 0)

    head_office_count = sum(1 for r in rows if r.get("involves_head_office"))
    nucc_count = sum(1 for r in rows if r.get("involves_nucc"))
    unionpay_count = sum(1 for r in rows if r.get("involves_unionpay"))
    key_org_count = sum(1 for r in rows if r.get("involves_key_org"))
    db_ddl_count = sum(1 for r in rows if r.get("involves_db_ddl"))
    big_table_ddl_count = sum(1 for r in rows if r.get("is_big_table_ddl"))
    high_privilege_count = sum(1 for r in rows if r.get("involves_high_privilege"))
    special_focus_count = sum(1 for r in rows if r.get("has_special_impact"))

    bucket_rank = {"risk_blocked": 0, "in_progress": 1, "not_started": 2, "finished": 3}
    ranked = sorted(
        [r for r in rows if r.get("progress_stage") != "completed"],
        key=lambda r: (bucket_rank.get(r.get("execution_bucket"), 2), str(r.get("orderId") or "")),
    )
    active_highlights = [
        {
            "orderId": r.get("orderId", ""),
            "order_category": r.get("order_category", "change"),
            "order_category_label": r.get("order_category_label", "变更"),
            "title": r.get("title", ""),
            "stage_label": r.get("progress_stage_label", ""),
            "current_step_summary": r.get("current_step_summary", ""),
            "progress_percent": r.get("progress_percent", 0),
            "risk_flags": r.get("risk_flags", []),
            "key_orgs": r.get("key_orgs", []),
            "involves_db_ddl": bool(r.get("involves_db_ddl")),
            "is_big_table_ddl": bool(r.get("is_big_table_ddl")),
            "involves_high_privilege": bool(r.get("involves_high_privilege")),
            "mode": change_execution_mode(r),
            "atom_done": int(r.get("atom_done") or 0),
            "atom_total": int(r.get("atom_total") or 0),
            "atom_pending": int(r.get("atom_pending") or 0),
        }
        for r in ranked[:3]
    ]

    return {
        "system": system_code,
        "total_orders": total_orders,
        "change_count": change_count,
        "release_count": release_count,
        "completed_count": completed_count,
        "in_progress_count": in_progress_count,
        "not_started_count": not_started_count,
        "rolled_back_count": rolled_back_count,
        "unfinished_count": unfinished_count,
        "risk_blocked_count": risk_blocked_count,
        "auto_count": auto_count,
        "manual_count": manual_count,
        "unknown_mode_count": unknown_mode_count,
        "auto_percent": auto_percent,
        "atom_total": atom_total,
        "atom_done": atom_done,
        "atom_running": atom_running,
        "atom_pending": atom_pending,
        "atom_failed": atom_failed,
        "atom_percent": atom_percent,
        "head_office_count": head_office_count,
        "nucc_count": nucc_count,
        "unionpay_count": unionpay_count,
        "key_org_count": key_org_count,
        "db_ddl_count": db_ddl_count,
        "big_table_ddl_count": big_table_ddl_count,
        "high_privilege_count": high_privilege_count,
        "special_focus_count": special_focus_count,
        "active_highlights": active_highlights,
    }


def summarize_change_board(enriched_rows):
    buckets = {"risk_blocked": 0, "in_progress": 0, "not_started": 0, "finished": 0}
    overdue_start = 0
    overtime = 0
    step_failed = 0
    in_progress_highlights = []
    not_started_highlights = []
    key_org_orders = []
    db_ddl_orders = []
    high_privilege_orders = []
    core_grouped = {code: [] for code in CORE_CHANGE_SYSTEMS}
    other_grouped = {}

    for row in enriched_rows:
        bucket = row.get("execution_bucket", "not_started")
        buckets[bucket] = buckets.get(bucket, 0) + 1
        overdue_start += bool(row.get("is_overdue_start"))
        overtime += bool(row.get("is_overtime"))
        step_failed += bool(row.get("step_failed"))

        sys_code = row.get("core_system") or normalize_change_system(row.get("system"))
        if sys_code in core_grouped:
            core_grouped[sys_code].append(row)
        else:
            other_grouped.setdefault(sys_code, []).append(row)

        if row.get("involves_key_org") and len(key_org_orders) < 10:
            key_org_orders.append({
                "orderId": row.get("orderId", ""),
                "core_system": sys_code,
                "order_category_label": row.get("order_category_label", "变更"),
                "title": row.get("title", ""),
                "key_orgs": row.get("key_orgs", []),
                "stage_label": row.get("progress_stage_label", ""),
                "current_step_summary": row.get("current_step_summary", ""),
                "atom_done": int(row.get("atom_done") or 0),
                "atom_total": int(row.get("atom_total") or 0),
            })
        if row.get("involves_db_ddl") and len(db_ddl_orders) < 10:
            db_ddl_orders.append({
                "orderId": row.get("orderId", ""),
                "core_system": sys_code,
                "order_category_label": row.get("order_category_label", "变更"),
                "title": row.get("title", ""),
                "is_big_table_ddl": bool(row.get("is_big_table_ddl")),
                "ddl_detail": row.get("ddl_detail", ""),
                "stage_label": row.get("progress_stage_label", ""),
            })
        if row.get("involves_high_privilege") and len(high_privilege_orders) < 10:
            high_privilege_orders.append({
                "orderId": row.get("orderId", ""),
                "core_system": sys_code,
                "order_category_label": row.get("order_category_label", "变更"),
                "title": row.get("title", ""),
                "privilege_order_ids": row.get("privilege_order_ids", []),
                "stage_label": row.get("progress_stage_label", ""),
            })

        if bucket in ("risk_blocked", "in_progress") and len(in_progress_highlights) < 5:
            in_progress_highlights.append({
                "orderId": row.get("orderId", ""),
                "system": row.get("system", ""),
                "core_system": sys_code,
                "order_category": row.get("order_category", "change"),
                "order_category_label": row.get("order_category_label", "变更"),
                "title": row.get("title", ""),
                "stage_label": row.get("progress_stage_label", ""),
                "current_step_summary": row.get("current_step_summary", ""),
                "progress_percent": row.get("progress_percent", 0),
                "risk_flags": row.get("risk_flags", []),
                "impact_badges": row.get("impact_badges", []),
                "atom_done": int(row.get("atom_done") or 0),
                "atom_total": int(row.get("atom_total") or 0),
                "atom_pending": int(row.get("atom_pending") or 0),
            })
        elif bucket == "not_started" and len(not_started_highlights) < 5:
            not_started_highlights.append({
                "orderId": row.get("orderId", ""),
                "system": row.get("system", ""),
                "core_system": sys_code,
                "order_category": row.get("order_category", "change"),
                "order_category_label": row.get("order_category_label", "变更"),
                "title": row.get("title", ""),
                "plannedStartTime": row.get("plannedStartTime", ""),
                "not_started_reason": row.get("not_started_reason", ""),
                "impact_badges": row.get("impact_badges", []),
                "atom_total": int(row.get("atom_total") or 0),
                "atom_pending": int(row.get("atom_pending") or 0),
            })

    core_systems = [_build_system_stats(code, core_grouped[code]) for code in CORE_CHANGE_SYSTEMS]
    other_systems = [_build_system_stats(code, other_grouped[code]) for code in sorted(other_grouped)]
    totals = _build_system_stats("ALL", enriched_rows)

    return {
        "total": len(enriched_rows),
        "buckets": buckets,
        "overdue_start_count": overdue_start,
        "overtime_count": overtime,
        "step_failed_count": step_failed,
        "core_system_order": list(CORE_CHANGE_SYSTEMS),
        "totals": totals,
        "core_systems": core_systems,
        "other_systems": other_systems,
        "special_highlights": {
            "key_org_orders": key_org_orders,
            "db_ddl_orders": db_ddl_orders,
            "high_privilege_orders": high_privilege_orders,
        },
        "in_progress_highlights": in_progress_highlights,
        "not_started_highlights": not_started_highlights,
        "stages": [{"key": k, "label": l, "percent": p} for k, l, p in CHANGE_STAGES],
        "not_started_reasons": list(NOT_STARTED_REASONS),
    }


class ChangeTrackingService:
    """Persistent cross-shift progress tracker for change orders."""

    def __init__(self, store):
        self.store = store

    def overrides_map(self, connection):
        rows = connection.execute("SELECT * FROM change_progress").fetchall()
        return {row["order_id"]: dict(row) for row in rows}

    def get(self, order_id):
        with self.store.connection() as connection:
            row = connection.execute("SELECT * FROM change_progress WHERE order_id=?", (order_id,)).fetchone()
            return dict(row) if row else None

    def update_progress(self, order_id, payload):
        order_id = str(order_id or "").strip()
        if not order_id or len(order_id) > 120:
            raise DomainError("变更工单号无效", 422, "VALIDATION_ERROR")
        stage = str(payload.get("stage") or "not_started").strip()
        if stage not in VALID_STAGES:
            raise DomainError("无效的变更执行阶段", 422, "VALIDATION_ERROR")
        current_step_note = str(payload.get("current_step_note") or "").strip()[:500]
        not_started_reason = str(payload.get("not_started_reason") or "").strip()[:200]
        next_shift_action = str(payload.get("next_shift_action") or "").strip()[:1000]
        rollback_ready = 1 if bool(payload.get("rollback_ready", False)) else 0
        updated_by = str(payload.get("updated_by") or "值班员").strip()[:100]
        steps_json = None
        if "steps" in payload and payload["steps"] is not None:
            steps_json = encode(_normalize_steps(payload["steps"]))
        impact_tags_json = None
        if isinstance(payload.get("impacts"), dict):
            raw_imp = payload["impacts"]
            cleaned_imp = {}
            for bool_key in (
                "involves_head_office", "involves_nucc", "involves_unionpay",
                "involves_db_ddl", "is_big_table_ddl", "involves_high_privilege",
            ):
                if bool_key in raw_imp and raw_imp[bool_key] is not None:
                    cleaned_imp[bool_key] = bool(raw_imp[bool_key])
            for str_key, limit in (("privilege_order_id", 120), ("ddl_detail", 200), ("impact_note", 300)):
                if str_key in raw_imp and raw_imp[str_key] is not None:
                    cleaned_imp[str_key] = str(raw_imp[str_key]).strip()[:limit]
            impact_tags_json = encode(cleaned_imp)
        stamp = domain.now()

        with self.store.connection(write=True) as connection:
            existing = connection.execute(
                "SELECT steps_json, impact_tags_json FROM change_progress WHERE order_id=?",
                (order_id,),
            ).fetchone()
            if steps_json is None and existing is not None:
                steps_json = existing["steps_json"]
            if impact_tags_json is None and existing is not None:
                impact_tags_json = existing["impact_tags_json"]
            connection.execute(
                "INSERT INTO change_progress(order_id,stage,current_step_note,not_started_reason,"
                "next_shift_action,rollback_ready,steps_json,impact_tags_json,updated_by,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(order_id) DO UPDATE SET stage=excluded.stage,current_step_note=excluded.current_step_note,"
                "not_started_reason=excluded.not_started_reason,next_shift_action=excluded.next_shift_action,"
                "rollback_ready=excluded.rollback_ready,steps_json=excluded.steps_json,"
                "impact_tags_json=excluded.impact_tags_json,"
                "updated_by=excluded.updated_by,updated_at=excluded.updated_at",
                (order_id, stage, current_step_note, not_started_reason, next_shift_action,
                 rollback_ready, steps_json, impact_tags_json, updated_by, stamp),
            )
            self.store.audit(
                connection, "change.progress", "change", order_id,
                "变更 {} 进度更新为「{}」{}".format(
                    order_id, STAGE_META[stage]["label"],
                    (" · " + current_step_note) if current_step_note else "",
                ),
                actor=updated_by,
                metadata={"stage": stage, "not_started_reason": not_started_reason},
            )
            row = connection.execute("SELECT * FROM change_progress WHERE order_id=?", (order_id,)).fetchone()
            return dict(row)
