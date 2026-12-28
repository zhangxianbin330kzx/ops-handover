"""值班副驾能力：跨班变化对比（Shift Diff）、30秒口播摘要、历史相似异常 RAG 与异常原因辅助起草（D3/E2/E3/E4）。"""
from collections import Counter
import json
import re

import requests

from . import assistant_gateway, domain
from .change_tracking import summarize_change_board
from .text import plain


def _tokenize(text):
    clean = re.sub(r"[^0-9a-zA-Z\u4e00-\u9fff]+", " ", str(text or "").casefold())
    tokens = set()
    for part in clean.split():
        if len(part) >= 2:
            tokens.add(part)
        if re.search(r"[\u4e00-\u9fff]", part) and len(part) > 2:
            for i in range(len(part) - 1):
                tokens.add(part[i:i + 2])
    return tokens


def _alert_signature(row):
    key = str(row.get("alertKey") or "").strip()
    if key:
        return key
    return "{}|{}".format(row.get("sproject") or "", str(row.get("summary") or "")[:60])


def _inspection_signature(row):
    return "{}|{}".format(row.get("system") or "", row.get("rule_name") or "")


def compute_shift_diff(store, record):
    """Compare current handover snapshot with the immediately preceding handover in SQLite."""
    mode = record.get("runtime_mode", "demo")
    with store.connection() as connection:
        prev_rows = connection.execute(
            "SELECT id,handover_date,handover,phase,created_at,body FROM handovers "
            "WHERE deleted_at IS NULL AND id!=? AND (handover_date<? OR (handover_date=? AND created_at<?)) "
            "ORDER BY handover_date DESC, created_at DESC LIMIT 10",
            (record["id"], record["handover_date"], record["handover_date"], record["created_at"]),
        ).fetchall()

    recent_records = []
    for row in prev_rows:
        parsed = json.loads(row["body"])
        if parsed.get("runtime_mode", "demo") == mode:
            recent_records.append(parsed)

    if not recent_records:
        return {
            "has_previous": False,
            "previous": None,
            "alerts": {"new": [], "persistent": [], "resolved": []},
            "inspections": {"new": [], "persistent": [], "resolved": []},
            "batch": {"remaining_delta": None, "new_abnormal_groups": [], "resolved_abnormal_groups": []},
            "online_switch_changes": [],
            "change_transitions": [],
        }

    previous = recent_records[0]
    curr_raw = record.get("snapshot", {}).get("raw", {})
    prev_raw = previous.get("snapshot", {}).get("raw", {})

    # Alerts diff + consecutive-shift persistence count
    curr_alerts = curr_raw.get("alerts") if isinstance(curr_raw.get("alerts"), list) else []
    prev_alerts = prev_raw.get("alerts") if isinstance(prev_raw.get("alerts"), list) else []
    prev_alert_sigs = {_alert_signature(row) for row in prev_alerts}
    curr_alert_sigs = {_alert_signature(row) for row in curr_alerts}

    def consecutive_alert_shifts(sig):
        count = 1
        for hist in recent_records:
            h_alerts = hist.get("snapshot", {}).get("raw", {}).get("alerts") or []
            if any(_alert_signature(r) == sig for r in h_alerts):
                count += 1
            else:
                break
        return count

    new_alerts, persistent_alerts = [], []
    for row in curr_alerts:
        sig = _alert_signature(row)
        status = str(row.get("status") or "").strip()
        summary = {"key": row.get("alertKey") or sig, "system": row.get("sproject") or "未提供",
                   "status": status or "未提供", "level": row.get("level") or "未提供",
                   "summary": plain(row.get("summary"))[:120]}
        if sig in prev_alert_sigs:
            if status not in ("已关闭", "已完成"):
                summary["shifts_persisted"] = consecutive_alert_shifts(sig)
                persistent_alerts.append(summary)
        else:
            new_alerts.append(summary)
    resolved_alerts = [
        {"key": row.get("alertKey") or _alert_signature(row), "system": row.get("sproject") or "未提供",
         "summary": plain(row.get("summary"))[:120]}
        for row in prev_alerts if _alert_signature(row) not in curr_alert_sigs
    ]

    # Inspections diff
    curr_insp = curr_raw.get("inspection") if isinstance(curr_raw.get("inspection"), list) else []
    prev_insp = prev_raw.get("inspection") if isinstance(prev_raw.get("inspection"), list) else []
    prev_insp_sigs = {_inspection_signature(row) for row in prev_insp}
    curr_insp_sigs = {_inspection_signature(row) for row in curr_insp}
    new_insp = [
        {"system": row.get("system") or "未提供", "rule_name": row.get("rule_name") or "未提供"}
        for row in curr_insp if _inspection_signature(row) not in prev_insp_sigs
    ]
    persistent_insp = [
        {"system": row.get("system") or "未提供", "rule_name": row.get("rule_name") or "未提供"}
        for row in curr_insp if _inspection_signature(row) in prev_insp_sigs
    ]
    resolved_insp = [
        {"system": row.get("system") or "未提供", "rule_name": row.get("rule_name") or "未提供"}
        for row in prev_insp if _inspection_signature(row) not in curr_insp_sigs
    ]

    # Batch diff
    curr_batch = record.get("snapshot", {}).get("supplemental", {}).get("batch", {})
    prev_batch = previous.get("snapshot", {}).get("supplemental", {}).get("batch", {})
    remaining_delta = None
    new_abn_batch, resolved_abn_batch = [], []
    if (curr_batch.get("status") == "ok" and isinstance(curr_batch.get("data"), list) and
            prev_batch.get("status") == "ok" and isinstance(prev_batch.get("data"), list)):
        curr_rem = sum(int(r.get("job_remains") or 0) for r in curr_batch["data"])
        prev_rem = sum(int(r.get("job_remains") or 0) for r in prev_batch["data"])
        remaining_delta = curr_rem - prev_rem
        curr_abn = {"{}-{}".format(r["system"], r["region"]) for r in curr_batch["data"] if r.get("is_abnormal") is True}
        prev_abn = {"{}-{}".format(r["system"], r["region"]) for r in prev_batch["data"] if r.get("is_abnormal") is True}
        new_abn_batch = sorted(curr_abn - prev_abn)
        resolved_abn_batch = sorted(prev_abn - curr_abn)

    # Online autoSwitch changes
    curr_online = record.get("snapshot", {}).get("supplemental", {}).get("online", {})
    prev_online = previous.get("snapshot", {}).get("supplemental", {}).get("online", {})
    switch_changes = []
    if (curr_online.get("status") == "ok" and isinstance(curr_online.get("data"), list) and
            prev_online.get("status") == "ok" and isinstance(prev_online.get("data"), list)):
        prev_sw = {r["code"]: r.get("autoSwitch") for r in prev_online["data"] if "code" in r}
        for row in curr_online["data"]:
            code = row.get("code")
            if code in prev_sw and prev_sw[code] != row.get("autoSwitch"):
                switch_changes.append({
                    "code": code,
                    "name": row.get("name") or code,
                    "previous": prev_sw[code],
                    "current": row.get("autoSwitch"),
                })

    # Change transitions
    curr_changes = {row.get("orderId"): row for row in domain.rows(record["snapshot"], "changes") if row.get("orderId")}
    prev_changes = {row.get("orderId"): row for row in domain.rows(previous["snapshot"], "changes") if row.get("orderId")}
    transitions = []
    for oid, row in curr_changes.items():
        if oid in prev_changes:
            prev_status = prev_changes[oid].get("orderStatus") or prev_changes[oid].get("group")
            curr_status = row.get("orderStatus") or row.get("group")
            if prev_status != curr_status:
                transitions.append({"orderId": oid, "system": row.get("system") or "", "from": prev_status, "to": curr_status})

    return {
        "has_previous": True,
        "previous": {
            "id": previous["id"],
            "handover_date": previous["handover_date"],
            "handover": previous["handover"],
            "handover_label": "早上交接" if previous["handover"] == "morning" else "晚上交接",
            "phase_label": domain.PHASES.get(previous["phase"], previous["phase"]),
        },
        "alerts": {"new": new_alerts[:10], "persistent": persistent_alerts[:10], "resolved": resolved_alerts[:10]},
        "inspections": {"new": new_insp[:10], "persistent": persistent_insp[:10], "resolved": resolved_insp[:10]},
        "batch": {
            "remaining_delta": remaining_delta,
            "new_abnormal_groups": new_abn_batch,
            "resolved_abnormal_groups": resolved_abn_batch,
        },
        "online_switch_changes": switch_changes,
        "change_transitions": transitions[:10],
    }


def generate_briefing(record, shift_diff, change_board, controls_data):
    """Build a 30-second red/yellow/green verbal handover briefing + copyable Markdown/text."""
    red, yellow, green = [], [], []
    snapshot = record["snapshot"]
    raw = snapshot.get("raw", {})

    # 1. Operational controls risks (overdue alert silences)
    ctrl_items = (controls_data or {}).get("items", [])
    active_ctrls = [c for c in ctrl_items if c.get("status") == "active" and c.get("kind") == "silence"]
    overdue_ctrls = [c for c in active_ctrls if c.get("is_overdue")]
    if overdue_ctrls:
        for item in overdue_ctrls[:3]:
            red.append("【告警屏蔽超期未解除】{} · {}（预计恢复 {}）".format(item["system_code"], item["summary"], item.get("expected_restore_at") or "未设"))
    other_active = [c for c in active_ctrls if not c.get("is_overdue")]
    if other_active:
        yellow.append("当前生效中告警屏蔽 {} 项，接班需按计划时间核实恢复。".format(len(other_active)))

    # 2. Failed data sources
    failed_reqs = [req["label"] for req in snapshot.get("requests", []) if req.get("status") != "ok"]
    if failed_reqs:
        red.append("数据采集未完整成功：{}（可使用单模块重试或补填缺项说明）。".format("、".join(failed_reqs)))

    # 3. Polaris inspections & open alerts
    insp = raw.get("inspection")
    if isinstance(insp, list):
        if insp:
            systems = sorted({str(r.get("system") or "未提供") for r in insp})
            red.append("北极星巡检发现 {} 项异常（涉及 {}），需重点核实处置进展。".format(len(insp), "、".join(systems[:4])))
        else:
            green.append("北极星巡检正常，无异常项。")

    alerts = raw.get("alerts")
    if isinstance(alerts, list):
        open_alerts = [r for r in alerts if str(r.get("status") or "").strip() not in ("已关闭", "已完成")]
        if open_alerts:
            red.append("告警大屏有 {} 条未关闭告警（共 {} 条），请接班优先跟进。".format(len(open_alerts), len(alerts)))
        else:
            green.append("告警大屏共 {} 条记录，全部已关闭/已完成。".format(len(alerts)))

    # 4. Batch monitoring
    batch = snapshot.get("supplemental", {}).get("batch", {})
    if batch.get("status") == "ok" and isinstance(batch.get("data"), list):
        abn = [r for r in batch["data"] if r.get("is_abnormal") is True]
        rem = sum(int(r.get("job_remains") or 0) for r in batch["data"])
        if abn:
            red.append("批次监控 {} 组异常（{}），累计剩余 {} 批未完成。".format(
                len(abn), "、".join("{}-{}".format(r["system"], r["region"]) for r in abn[:3]), rem
            ))
        elif rem:
            yellow.append("批次监控无异常，当前尚余 {} 批运行中。".format(rem))
        else:
            green.append("批次监控全部完成，无异常。")

    # 5. Changes step progress & not-started highlights
    if change_board and change_board.get("total", 0) > 0:
        b = change_board["buckets"]
        if b.get("risk_blocked"):
            red.append("变更交接有 {} 单存在阻塞/延期/超时风险（延期未启 {}、超时 {}、步骤失败 {}）。".format(
                b["risk_blocked"], change_board["overdue_start_count"],
                change_board["overtime_count"], change_board["step_failed_count"]
            ))
        if b.get("in_progress"):
            top_ip = "；".join("{}({}: {})".format(x["orderId"], x["system"], x["current_step_summary"])
                              for x in change_board.get("in_progress_highlights", [])[:2])
            yellow.append("进行中变更 {} 单：{}。".format(b["in_progress"], top_ip or "请查看变更进度看板"))
        if b.get("not_started"):
            yellow.append("未开始变更 {} 单，请按计划窗口跟进启动与前置条件。".format(b["not_started"]))
        t = change_board.get("totals") or {}
        if t.get("special_focus_count"):
            sp = []
            if t.get("key_org_count"):
                sp.append("涉及总行/网联/银联 {} 单（总行 {}、网联 {}、银联 {}）".format(
                    t["key_org_count"], t.get("head_office_count", 0), t.get("nucc_count", 0), t.get("unionpay_count", 0)
                ))
            if t.get("db_ddl_count"):
                sp.append("涉及数据库/大表DDL {} 单（其中大表DDL {} 单）".format(t["db_ddl_count"], t.get("big_table_ddl_count", 0)))
            if t.get("high_privilege_count"):
                sp.append("涉及高权申请 {} 单".format(t["high_privilege_count"]))
            if sp:
                yellow.append("变更重点高敏项：" + "；".join(sp) + "，接班请重点核对审批与窗口影响。")
        if not b.get("risk_blocked") and not b.get("in_progress") and not b.get("not_started"):
            green.append("本班变更共 {} 单，全部已收口完成。".format(change_board["total"]))

    # 6. Todos & persistent shift diff
    todos = raw.get("todos")
    if isinstance(todos, list):
        urgent = [r for r in todos if r.get("urgency") in ("紧急", "高")]
        total_todos = len(todos) + len(record.get("manuals", []))
        if urgent:
            yellow.append("值班待办共 {} 项，其中 {} 项为紧急/高优先级，请接班优先处理。".format(total_todos, len(urgent)))
        elif total_todos:
            yellow.append("值班待办共 {} 项，已纳入核对清单。".format(total_todos))
        else:
            green.append("当前无未关闭值班待办。")

    if shift_diff and shift_diff.get("has_previous"):
        pers = shift_diff["alerts"]["persistent"]
        if pers:
            yellow.append("跨班持续告警 {} 条（如 {} 已持续 {} 个班次），建议升级根因治理。".format(
                len(pers), pers[0]["key"], pers[0].get("shifts_persisted", 2)
            ))
        if shift_diff["online_switch_changes"]:
            yellow.append("自动切换开关较上一班发生变化：{}。".format(
                "、".join(item["code"] for item in shift_diff["online_switch_changes"])
            ))

    # Build copyable Markdown & plain text
    title = "{} · {} 30秒交接口播摘要".format(
        record["handover_date"], "早上交接（晚班→白班）" if record["handover"] == "morning" else "晚上交接（白班→晚班）"
    )
    people = domain.role_line(record)
    md_lines = ["## " + title, "", "> " + people, ""]
    if red:
        md_lines.append("### 🔴 立即处理 / 高风险")
        md_lines.extend("- " + line for line in red)
        md_lines.append("")
    if yellow:
        md_lines.append("### 🟡 持续关注 / 跨班跟进")
        md_lines.extend("- " + line for line in yellow)
        md_lines.append("")
    if green:
        md_lines.append("### 🟢 平稳项")
        md_lines.extend("- " + line for line in green)
        md_lines.append("")

    markdown = "\n".join(md_lines).strip()
    plain_text = re.sub(r"^#{1,3}\s+|^>\s+", "", markdown, flags=re.MULTILINE)
    return {
        "title": title,
        "people": people,
        "generated_at": domain.now(),
        "red": red,
        "yellow": yellow,
        "green": green,
        "markdown": markdown,
        "plain_text": plain_text,
    }


def find_similar_history(store, record, *, system="", query="", limit=5):
    """Search historical handovers (past 30 days) & issue ledger wiki links for similar incidents (E4)."""
    mode = record.get("runtime_mode", "demo")
    sys_target = str(system or "").strip().casefold()
    query_tokens = _tokenize(query)
    if not sys_target and not query_tokens:
        return []

    matches = []
    with store.connection() as connection:
        # 1. Search past handover exception reasons
        rows = connection.execute(
            "SELECT id,handover_date,handover,body FROM handovers "
            "WHERE deleted_at IS NULL AND id!=? ORDER BY handover_date DESC, created_at DESC LIMIT 60",
            (record["id"],),
        ).fetchall()
        for row in rows:
            hist = json.loads(row["body"])
            if hist.get("runtime_mode", "demo") != mode:
                continue
            reasons = hist.get("exception_reasons") or {}
            if not reasons:
                continue
            for ex in domain.exception_items(hist):
                reason_text = (ex.get("reason") or "").strip()
                if not reason_text:
                    continue
                haystack = "{} {}".format(ex.get("title") or "", reason_text)
                score = 0
                if sys_target and sys_target in haystack.casefold():
                    score += 3
                overlap = query_tokens & _tokenize(haystack)
                score += len(overlap)
                if score >= 2:
                    matches.append({
                        "score": score,
                        "source": "handover_history",
                        "date": row["handover_date"],
                        "handover": "早班" if row["handover"] == "morning" else "晚班",
                        "title": ex.get("title") or "",
                        "reason": reason_text[:300],
                        "wiki_url": "",
                        "jira_key": "",
                    })

        # 2. Search handover_issues ledger (including knowledge base links!)
        issue_rows = connection.execute(
            "SELECT issue_no,system_code,reason_type,title,content_text,remark,jira_key,wiki_url,created_at,status "
            "FROM handover_issues WHERE runtime_mode=? ORDER BY created_at DESC LIMIT 100",
            (mode,),
        ).fetchall()
        for row in issue_rows:
            haystack = "{} {} {} {}".format(row["system_code"], row["title"], row["content_text"], row["remark"])
            score = 0
            if sys_target and sys_target in str(row["system_code"] or "").casefold():
                score += 4
            overlap = query_tokens & _tokenize(haystack)
            score += len(overlap)
            if score >= 2:
                matches.append({
                    "score": score,
                    "source": "issue_ledger",
                    "date": str(row["created_at"] or "")[:10],
                    "handover": "事项 #" + str(row["issue_no"]) + " · " + row["reason_type"],
                    "title": row["title"],
                    "reason": (row["remark"] or row["content_text"] or "")[:300],
                    "wiki_url": row["wiki_url"] or "",
                    "jira_key": row["jira_key"] or "",
                })

    matches.sort(key=lambda item: (-item["score"], item["date"]), reverse=False)
    seen = set()
    unique = []
    for item in matches:
        sig = (item["title"], item["reason"][:60])
        if sig in seen:
            continue
        seen.add(sig)
        unique.append(item)
        if len(unique) >= limit:
            break
    return unique


def draft_exception_reason(store, record, item_id):
    """Generate a structured, compliant, editable exception reason draft (human-in-the-loop, E2)."""
    exceptions = domain.exception_items(record)
    target = next((ex for ex in exceptions if ex["id"] == item_id), None)
    if target is None:
        return None

    group = target["group"]
    items_map = {item["id"]: item for item in domain.listed_items(record)}
    listed = items_map.get(item_id)
    system = (listed["system"] if listed else target.get("system")) or "相关系统"
    raw = (listed or {}).get("raw") or {}

    if group == "inspection":
        rule = raw.get("rule_name") or target["title"]
        detail = plain(raw.get("check_result") or "")[:200]
        similar = find_similar_history(store, record, system=system, query=rule + " " + detail, limit=2)
        lines = [
            "异常对象：{} - {}".format(system, rule),
            "现象摘要：{}".format(detail or "北极星巡检检出异常，已核对监控指标与日志"),
            "当前处置：值班人员已介入核查对应节点运行状态，确认业务联机交易未受影响，后续持续跟踪恢复情况。",
        ]
    elif group == "alerts":
        summary = plain(raw.get("summary") or target["title"])[:200]
        level = raw.get("level") or "告警"
        status = raw.get("status") or "待处理"
        similar = find_similar_history(store, record, system=system, query=summary, limit=2)
        lines = [
            "异常对象：{}（{} · 当前状态：{}）".format(target["title"], level, status),
            "告警现象：{}".format(summary),
            "排查与动作：已核查应用日志与监控趋势，正在定位具体触发原因；如涉及关联变更或批次任务，已同步相关负责人跟进。",
        ]
    else:
        batch = record["snapshot"].get("supplemental", {}).get("batch", {})
        row = next((r for r in (batch.get("data") or [])
                    if r.get("system") == target.get("system") and r.get("region") == target.get("region")), {})
        abn_detail = (row.get("abnormal_detail") or "").strip()[:200]
        remains = row.get("job_remains", 0)
        similar = find_similar_history(store, record, system=system, query=abn_detail or target["title"], limit=2)
        lines = [
            "异常对象：{} 批次（当前剩余 {} 批）".format(target["title"], remains),
            "异常明细：{}".format(abn_detail or "接口标记存在异常批次，已逐项核对失败/逾期作业名单"),
            "处理进展：已核实异常作业报错日志并联系对应应用值班评估重跑条件，未完成批次继续由接班人员跟进收口。",
        ]

    if similar:
        ref = similar[0]
        lines.append("历史参考（{} {}）：{}".format(ref["date"], ref["handover"], ref["reason"][:120]))

    return {
        "item_id": item_id,
        "group": group,
        "draft": "\n".join(lines),
        "similar_history": similar,
        "source": "copilot_telemetry_rag",
    }


def _rule_change_summary(record, change_board):
    """Build a crisp, 100%-factual Chinese shift handover summary of changes, releases, modes, and atomic steps."""
    shift_label = "早上交接（晚班→白班）" if record.get("handover") == "morning" else "晚上交接（白班→晚班）"
    totals = (change_board or {}).get("totals") or {}
    core_systems = (change_board or {}).get("core_systems") or []
    other_systems = (change_board or {}).get("other_systems") or []
    total_orders = int(totals.get("total_orders") or 0)

    if total_orders == 0:
        return (
            "【{} · 变更与发布汇总】\n"
            "本班次 9 大核心系统（PAY/ACT/AUTH/DASP/DPS/LMP/CIMS/BPC/DSI）均无变更与发布工单，接班无需跟进变更收口。"
        ).format(shift_label)

    lines = [
        "【{} · 变更与发布全景汇总（{}）】".format(shift_label, record.get("handover_date", "")),
        "1. 整体概览：共 {} 单（变更 {} 单、发布 {} 单）；已完成 {} 单、执行中 {} 单、未开始 {} 单（未完成合计 {} 单{}）；"
        "执行方式为自动化 {} 单、人工 {} 单{}；原子任务共 {} 个（已完成 {}、执行中 {}、待执行 {}{}）。".format(
            total_orders,
            totals.get("change_count", 0),
            totals.get("release_count", 0),
            totals.get("completed_count", 0),
            totals.get("in_progress_count", 0),
            totals.get("not_started_count", 0),
            totals.get("unfinished_count", 0),
            "，风险/阻塞 {} 单".format(totals.get("risk_blocked_count", 0)) if totals.get("risk_blocked_count") else "",
            totals.get("auto_count", 0),
            totals.get("manual_count", 0),
            "、未标注 {} 单".format(totals.get("unknown_mode_count", 0)) if totals.get("unknown_mode_count") else "",
            totals.get("atom_total", 0),
            totals.get("atom_done", 0),
            totals.get("atom_running", 0),
            totals.get("atom_pending", 0),
            "、失败 {}".format(totals.get("atom_failed", 0)) if totals.get("atom_failed") else "",
        ),
        "2. 分系统明细：",
    ]

    idle_systems = []
    for item in list(core_systems) + list(other_systems):
        if not item.get("total_orders"):
            idle_systems.append(item["system"])
            continue
        atom_part = "原子 {}/{}（执行中 {}、待执行 {}{}）".format(
            item.get("atom_done", 0),
            item.get("atom_total", 0),
            item.get("atom_running", 0),
            item.get("atom_pending", 0),
            "、失败 {}".format(item.get("atom_failed", 0)) if item.get("atom_failed") else "",
        )
        special_tags = []
        if item.get("head_office_count"):
            special_tags.append("总行{}".format(item["head_office_count"]))
        if item.get("nucc_count"):
            special_tags.append("网联{}".format(item["nucc_count"]))
        if item.get("unionpay_count"):
            special_tags.append("银联{}".format(item["unionpay_count"]))
        if item.get("db_ddl_count"):
            special_tags.append("大表DDL{}".format(item["big_table_ddl_count"]) if item.get("big_table_ddl_count") else "DB{}".format(item["db_ddl_count"]))
        if item.get("high_privilege_count"):
            special_tags.append("高权{}".format(item["high_privilege_count"]))
        special_part = "｜重点：{}".format("、".join(special_tags)) if special_tags else ""
        risk_part = "【风险/阻塞 {} 单】".format(item["risk_blocked_count"]) if item.get("risk_blocked_count") else ""
        lines.append(
            "- {}：共 {} 单（变更 {}、发布 {}）｜已完成 {}、执行中 {}、未开始 {}（未完成 {}）｜自动 {}、人工 {}｜{}{}{}".format(
                item["system"],
                item["total_orders"],
                item.get("change_count", 0),
                item.get("release_count", 0),
                item.get("completed_count", 0),
                item.get("in_progress_count", 0),
                item.get("not_started_count", 0),
                item.get("unfinished_count", 0),
                item.get("auto_count", 0),
                item.get("manual_count", 0),
                atom_part,
                special_part,
                " " + risk_part if risk_part else "",
            )
        )

    if idle_systems:
        lines.append("- 无变更/发布系统：{}".format("、".join(idle_systems)))

    special = (change_board or {}).get("special_highlights") or {}
    key_org_orders = special.get("key_org_orders") or []
    db_ddl_orders = special.get("db_ddl_orders") or []
    hp_orders = special.get("high_privilege_orders") or []
    if key_org_orders or db_ddl_orders or hp_orders:
        lines.append("3. 重点高敏专项识别（总行/网联/银联 · 数据库大表DDL · 高权申请）：")
        if key_org_orders:
            org_items = "；".join(
                "{} {}（{}·{}·涉及{}）".format(
                    o["core_system"], o["orderId"], o["order_category_label"], o["stage_label"], "/".join(o.get("key_orgs") or [])
                )
                for o in key_org_orders[:6]
            )
            lines.append("- 涉及总行/网联/银联（共 {} 单，总行 {} / 网联 {} / 银联 {}）：{}".format(
                totals.get("key_org_count", len(key_org_orders)),
                totals.get("head_office_count", 0),
                totals.get("nucc_count", 0),
                totals.get("unionpay_count", 0),
                org_items,
            ))
        if db_ddl_orders:
            ddl_items = "；".join(
                "{} {}（{}·{}）{}".format(
                    o["core_system"], o["orderId"], "大表DDL" if o.get("is_big_table_ddl") else "数据库",
                    o["stage_label"], ("[" + o["ddl_detail"] + "]") if o.get("ddl_detail") else ""
                )
                for o in db_ddl_orders[:6]
            )
            lines.append("- 涉及数据库/大表DDL（共 {} 单，其中大表DDL {} 单）：{}".format(
                totals.get("db_ddl_count", len(db_ddl_orders)),
                totals.get("big_table_ddl_count", 0),
                ddl_items,
            ))
        if hp_orders:
            hp_items = "；".join(
                "{} {}（{}·{}）{}".format(
                    o["core_system"], o["orderId"], o["order_category_label"], o["stage_label"],
                    ("[高权单:" + ",".join(o["privilege_order_ids"]) + "]") if o.get("privilege_order_ids") else ""
                )
                for o in hp_orders[:6]
            )
            lines.append("- 涉及高权申请（共 {} 单）：{}".format(
                totals.get("high_privilege_count", len(hp_orders)), hp_items
            ))

    focus = []
    for h in (change_board.get("in_progress_highlights") or [])[:4]:
        flags = "【{}】".format("、".join(h["risk_flags"])) if h.get("risk_flags") else ""
        focus.append(
            "{} {}（{}·{}）：{}（原子 {}/{}，待执行 {}）{}".format(
                h.get("core_system") or h.get("system"),
                h.get("orderId"),
                h.get("order_category_label", "变更"),
                h.get("stage_label", "执行中"),
                h.get("current_step_summary") or h.get("title"),
                h.get("atom_done", 0),
                h.get("atom_total", 0),
                h.get("atom_pending", 0),
                flags,
            )
        )
    for h in (change_board.get("not_started_highlights") or [])[:3]:
        focus.append(
            "{} {}（{}·未开始）：计划 {}，原因：{}（待执行原子 {}）".format(
                h.get("core_system") or h.get("system"),
                h.get("orderId"),
                h.get("order_category_label", "变更"),
                h.get("plannedStartTime") or "未提供",
                h.get("not_started_reason") or "待按窗口启动",
                h.get("atom_pending", 0),
            )
        )
    step_no = "4" if (key_org_orders or db_ddl_orders or hp_orders) else "3"
    if focus:
        lines.append("{}. 接班重点跟进：".format(step_no))
        for line in focus:
            lines.append("- " + line)
    else:
        lines.append("{}. 接班建议：本班所有变更与发布已全部完成收口，接班保持常规业务指标观察即可。".format(step_no))
    return "\n".join(lines)


def generate_change_summary(record, change_board, ai_runtime=None):
    """Generate a shift-handover Change & Release summary using configured LLM with deterministic fallback."""
    rule_summary = _rule_change_summary(record, change_board)
    stamp = domain.now()

    if not ai_runtime or not assistant_gateway.configured(ai_runtime):
        return {
            "mode": "rule",
            "model": "",
            "summary": rule_summary,
            "generated_at": stamp,
            "fallback_note": "当前未启用大模型，已由内置统计引擎生成精准交接汇总（可在「平台设置 → AI 大模型配置」开启大模型智能润色）",
        }

    url, key, model, max_tokens, _ = assistant_gateway.configuration(ai_runtime)
    shift_label = "早上交接（晚班→白班）" if record.get("handover") == "morning" else "晚上交接（白班→晚班）"
    compact_payload = {
        "handover_date": record.get("handover_date"),
        "shift": shift_label,
        "totals": change_board.get("totals"),
        "core_systems": [
            {
                "system": s["system"],
                "total_orders": s["total_orders"],
                "change_count": s["change_count"],
                "release_count": s["release_count"],
                "completed_count": s["completed_count"],
                "in_progress_count": s["in_progress_count"],
                "not_started_count": s["not_started_count"],
                "unfinished_count": s["unfinished_count"],
                "risk_blocked_count": s["risk_blocked_count"],
                "auto_count": s["auto_count"],
                "manual_count": s["manual_count"],
                "atom_total": s["atom_total"],
                "atom_done": s["atom_done"],
                "atom_running": s["atom_running"],
                "atom_pending": s["atom_pending"],
                "atom_failed": s["atom_failed"],
                "head_office_count": s.get("head_office_count", 0),
                "nucc_count": s.get("nucc_count", 0),
                "unionpay_count": s.get("unionpay_count", 0),
                "db_ddl_count": s.get("db_ddl_count", 0),
                "big_table_ddl_count": s.get("big_table_ddl_count", 0),
                "high_privilege_count": s.get("high_privilege_count", 0),
                "active_highlights": s.get("active_highlights", []),
            }
            for s in (change_board.get("core_systems") or [])
        ],
        "other_systems": change_board.get("other_systems") or [],
        "special_highlights": change_board.get("special_highlights") or {},
        "in_progress_highlights": change_board.get("in_progress_highlights") or [],
        "not_started_highlights": change_board.get("not_started_highlights") or [],
    }

    system_prompt = (
        "你是资深金融运维值班交接助手。请根据提供的 JSON 变更与发布统计数据，"
        "为接班人输出一段结构清晰、语言干练、可直接用于口播和值班群沟通的中文变更交接汇总。\n"
        "严格要求：\n"
        "1. 所有数字必须 100% 忠实于输入 JSON，严禁编造或推测不存在的数据。\n"
        "2. 依次包含：① 本班整体概况（变更数、发布数、已完成/执行中/未开始/未完成、自动化/人工、原子任务已完成/执行中/待执行/失败）；"
        "② 9 大核心系统（PAY、ACT、AUTH、DASP、DPS、LMP、CIMS、BPC、DSI）逐系统速览（有工单的系统明确写出变更/发布、完成状态、自动/人工、原子进度，无工单的系统合并一行列出）；"
        "③ 重点高敏专项提醒（明确点出哪些系统和工单涉及总行、网联、银联，哪些涉及数据库/大表DDL，哪些涉及高权申请及关联高权单号）；"
        "④ 接班重点关注与风险提示（阻塞/延期/执行中正在哪一步、未开始计划与待执行原子数）。\n"
        "3. 直接输出纯文本/简洁项目符号，总长度控制在 350~750 字，不要输出 JSON 或 Markdown 代码块。"
    )
    user_prompt = "请生成本次值班交接的变更与发布汇总：\n" + json.dumps(compact_payload, ensure_ascii=False)

    try:
        response = requests.post(
            url,
            headers={
                "Authorization": "Bearer " + key,
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
            json={
                "model": model,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                "stream": False,
                "max_tokens": min(1400, int(max_tokens or 1400)),
                "temperature": 0.2,
            },
            timeout=(6, 28),
            allow_redirects=False,
        )
        if response.status_code != 200:
            raise RuntimeError("HTTP " + str(response.status_code))
        data = response.json()
        choices = data.get("choices") or []
        content = ""
        if choices and isinstance(choices[0], dict):
            msg = choices[0].get("message") or {}
            content = str(msg.get("content") or "").strip()
        if not content:
            raise RuntimeError("EMPTY_CONTENT")
        return {
            "mode": "ai",
            "model": model,
            "summary": content,
            "generated_at": stamp,
            "fallback_note": "",
        }
    except Exception:
        return {
            "mode": "rule",
            "model": model,
            "summary": rule_summary,
            "generated_at": stamp,
            "fallback_note": "大模型网关暂不可用或返回异常，已自动切换为内置统计引擎生成精准汇总",
        }
