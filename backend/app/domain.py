from collections import Counter
from datetime import datetime
import json
from uuid import NAMESPACE_URL, uuid4, uuid5

from .integrations.collection import GROUPS, LABELS, keys_for
from .text import plain
from .integrations.handover_info import INFO_LABELS, info_notice_lines
from .integrations.rights import review_items as rights_review_items, rights_notice_lines
from .integrations.supplemental import notice_lines
from .integrations.duty import CST, member_key
from .changes import automation_label, snapshot_groups, statistics
from .reason_validation import reason_error

PHASES = {"DRAFT": "待交班人发起", "READY": "待完成本轮推送", "PENDING_CONFIRM": "待接班人核对确认",
          "REJECTED": "已退回，待补充", "CONFIRMED": "交接已完成", "CONFIRMED_WITH_NOTE": "已带批注完成交接"}


def now():
    return datetime.now(CST).isoformat(timespec="seconds")


def rows(snapshot, key):
    value = snapshot["raw"].get(key, [])
    if key != "changes" or value == []:
        return value
    return [{**row, "group": label, "group_key": group} for group, label in GROUPS for row in value[group]]


def snapshot_items(snapshot, handover):
    result = []
    for key in keys_for(handover):
        request = next(item for item in snapshot["requests"] if item["key"] == key)
        records = rows(snapshot, key)
        if request["status"] != "ok":
            result.append({"id": key + "-empty", "key": key, "title": LABELS[key] + "获取失败", "detail": request["message"], "bad": False})
        elif not records:
            normal = {"inspection": "北极星巡检正常", "alerts": "告警大屏监控无告警信息", "changes": "本次无变更信息", "todos": "当前无待办事项"}
            result.append({"id": key + "-empty", "key": key, "title": normal[key], "detail": "核对本次返回的空列表", "bad": False})
        else:
            for row in records:
                if key == "inspection":
                    title = f"{row.get('system', '—')} · {row.get('rule_name', '—')} · 异常"
                    detail = str(row.get("check_time", "")) + "\n" + plain(row.get("check_result"))
                elif key == "alerts":
                    title = f"{row.get('alertKey', '—')} · {row.get('sproject', '—')} · {row.get('level', '—')} / {row.get('status', '—')}"
                    detail = plain(row.get("summary"))
                elif key == "changes":
                    title = f"{row.get('orderId', '—')} · {row.get('system', '—')} · {row.get('orderStatus', '—')}"
                    detail = f"提单人：{row.get('beater', '—')}；执行人：{row.get('executer', '—')}"
                else:
                    title = str(row.get("jira_key") or "未提供单号") + " · 待办事项"
                    detail = f"经办人：{row.get('assignee', '—')}；交接人：{row.get('handover_by', '—')}\n" + plain(row.get("handover_content"))
                result.append({"id": uuid4().hex, "key": key, "title": title, "detail": detail, "bad": key == "inspection"})
    result.append(batch_review_item(snapshot))
    for key, label in INFO_LABELS.items():
        module = snapshot.get("supplemental", {}).get(key)
        if module is None:
            continue
        detail = "本次共 {} 条".format(len(module["data"])) if module["status"] == "ok" else module["message"]
        result.append({"id": key + "-review", "key": key, "title": "核对" + label,
                       "detail": detail, "bad": False})
    if handover == "evening" and "rights" in snapshot.get("supplemental", {}):
        result.extend(rights_review_items(snapshot["supplemental"]["rights"]))
    return result


def batch_review_item(snapshot):
    batch = snapshot["supplemental"]["batch"]
    ready = batch["status"] == "ok"
    return {"id": "batch-review", "key": "batch",
            "title": "核对批次监控" if ready else "批次状态待核实",
            "detail": "核对本班批次快照的异常、完成及忽略情况。" if ready else batch["message"],
            "bad": False}


def collection_gaps(record):
    notes = record.get("collection_exceptions", {})
    if not notes:
        return []
    keys = keys_for(record["handover"])
    result = []
    for request in record["snapshot"]["requests"]:
        key = request["key"]
        note = notes.get(key)
        if key not in keys or request["status"] == "ok" or not isinstance(note, str) or not note.strip() or reason_error(note):
            continue
        result.append({"id": "collection-gap-" + key, "key": key, "label": LABELS[key],
                       "status": request["status"], "message": request["message"], "note": note.strip()})
    return result


def confirmation_items(record):
    gaps = collection_gaps(record)
    gap_placeholders = {gap["key"] + "-empty" for gap in gaps}
    items = [item for item in record["snapshot"]["items"]
             if item["id"] not in gap_placeholders and
             not (record["manuals"] and item["id"] == "todos-empty" and "todos" in record["snapshot"]["raw"])]
    items.extend({"id": gap["id"], "key": gap["key"], "title": "知悉" + gap["label"] + "采集缺项",
                  "detail": gap["note"], "bad": False, "collection_gap": gap} for gap in gaps)
    # Upgrade open legacy handovers, but never add a missing check to a closed archive.
    if not any(item["key"] == "batch" for item in items) and (
        ("batch-review" in record["checks"]) or
        (not record.get("archived_at") and record["phase"] in ("DRAFT", "READY", "PENDING_CONFIRM"))
    ):
        items.append(batch_review_item(record["snapshot"]))
    return items + [{"id": "manual-" + item["id"], "key": "todos", "title": "[本班补充] " + item["title"],
                     "detail": f"{item['sys']}；责任人：{item['owner']}；来源：{item['source']}\n{item['note']}", "bad": False}
                    for item in record["manuals"]]


def exception_items(record):
    snapshot = record["snapshot"]
    reasons = record.get("exception_reasons", {})
    alerts = iter(snapshot.get("raw", {}).get("alerts", []))
    result = []
    for item in snapshot.get("items", []):
        key, item_id = item["key"], item["id"]
        if item_id.endswith("-empty") or key not in ("inspection", "alerts"):
            continue
        if key == "alerts" and str(next(alerts, {}).get("status") or "").strip() in ("已关闭", "已完成"):
            continue
        result.append({"id": item_id, "group": key, "title": item["title"], "reason": reasons.get(item_id, "")})
    batch = snapshot.get("supplemental", {}).get("batch", {})
    if batch.get("status") == "ok" and isinstance(batch.get("data"), list):
        for row in batch["data"]:
            if row["is_abnormal"] is True:
                identity = json.dumps([snapshot.get("exception_scope", ""), row["system"], row["region"]])
                item_id = "batch-" + uuid5(NAMESPACE_URL, identity).hex
                result.append({"id": item_id, "group": "batch", "title": row["system"] + " · " + row["region"],
                               "system": row["system"], "region": row["region"], "reason": reasons.get(item_id, "")})
    return result


def check_counts(record):
    items = confirmation_items(record)
    return {"total": len(items),
            "checked": sum(record["checks"].get(item["id"]) is True for item in items),
            "annotated": sum(bool(record["notes"].get(item["id"], "").strip()) for item in items)}


def listed_items(record):
    """Project persisted item identities onto their immutable source rows."""
    sources = {key: iter(rows(record["snapshot"], key)) for key in keys_for(record["handover"])}
    manuals = {"manual-" + item["id"]: item for item in record["manuals"]}
    result = []
    for item in confirmation_items(record):
        key, item_id = item["key"], item["id"]
        manual = manuals.get(item_id)
        gap = item.get("collection_gap")
        source = manual or ({} if gap or key in INFO_LABELS or key in ("batch", "rights") or item_id.endswith("-empty") else next(sources[key], {}))
        if manual:
            system, status, level, time, reference = manual["sys"], "本班补充", "未提供", manual["deadline"], "人工补充"
        elif gap:
            system, status, level, time, reference = None, "待核实", None, None, gap["label"]
        elif key in INFO_LABELS or key == "rights":
            system, level, time = None, None, None
            reference = item["title"] if key == "rights" else INFO_LABELS[key]
            status = "待核实" if record["snapshot"]["supplemental"][key]["status"] != "ok" else "已采集"
        elif key == "batch":
            system, level, time, reference = None, None, None, "批次监控"
            status = "待核实" if record["snapshot"]["supplemental"]["batch"]["status"] != "ok" else "批次快照"
        elif key == "inspection":
            system, status, level, time, reference = source.get("system"), source.get("analyse_status"), None, source.get("check_time"), source.get("rule_name")
        elif key == "alerts":
            system, status, level, time, reference = source.get("sproject"), source.get("status"), source.get("level"), source.get("createTime"), source.get("alertKey")
        elif key == "changes":
            system, status, level, time, reference = (source.get("system"), source.get("orderStatus"), None,
                                                    source.get("beginTime") or source.get("endTime"), source.get("orderId"))
        else:
            # Support native ledger issues (with system/urgency/reason_type) as well as legacy upstream todos.
            system = source.get("system") or source.get("project_id") if source.get("source") == "ledger" else None
            status = source.get("jira_status") or source.get("status")
            level = source.get("urgency") if source.get("source") == "ledger" else None
            time, reference = source.get("handover_time"), source.get("jira_key")
        clean = lambda value: str(value).strip() if value is not None and str(value).strip() else "未提供"
        result.append({**item, "system": clean(system), "status": clean(status), "level": clean(level),
                       "time": str(time).strip() if time is not None else "", "reference": reference or "—", "manual_id": manual["id"] if manual else None,
                       "checked": record["checks"].get(item_id) is True, "note": record["notes"].get(item_id, ""),
                       "raw": source})
    return result


def exception_gate_active(record):
    # 已经开始的旧轮次没有原因字段，且 READY 不可编辑；不追溯阻断交班。
    return record["phase"] in ("DRAFT", "REJECTED") or (record["phase"] == "READY" and bool(record.get("paired_round")))


def _todo_preview(item):
    source = item["raw"]
    manual = bool(item["manual_id"])
    ledger = source.get("source") == "ledger"
    reference = " ".join(str(item["reference"]).split())
    values = {"title": source.get("title") if (manual or ledger) and source.get("title") else
              reference if reference not in ("", "—", "未提供") else "未提供单号",
              "status": item["status"], "system": item["system"], "reference": item["reference"],
              "time": item["time"], "time_label": "办理期限" if manual else "交接时间",
              "owner": source.get("owner" if manual else "assignee"),
              "detail": plain(source.get("note" if manual else "handover_content"))}
    if ledger:
        values["urgency"] = source.get("urgency") or ""
        values["reason_type"] = source.get("reason_type") or ""
    result = {"id": item["id"]}
    for key, value in values.items():
        text = " ".join(str(value if value is not None else "").split())
        limit = {"title": 100, "detail": 200}.get(key, 80)
        result[key] = text if len(text) <= limit else text[:limit - 1] + "…"
    return result


def item_summary(record, items=None):
    items = listed_items(record) if items is None else items
    groups = {}
    keys = keys_for(record["handover"])
    special = ("batch", *INFO_LABELS, "rights")
    present = {item["key"] for item in items}
    keys.extend(key for key in special if key in present)
    for key in keys:
        selected = [item for item in items if item["key"] == key]
        request_status = (record["snapshot"]["supplemental"][key]["status"] if key in special else
                          next(row["status"] for row in record["snapshot"]["requests"] if row["key"] == key))
        records = [item for item in selected if not item["id"].endswith("-empty") and not item.get("collection_gap")]
        if key == "rights":
            records = [item for item in records if item["id"] != "rights-review"]
        if key == "batch" and request_status != "ok":
            records = []  # Acknowledging unavailable data is a check, not a collected business record.
        groups[key] = {"total": len(selected), "checked": sum(item["checked"] for item in selected),
                       "record_total": (len(record["snapshot"]["supplemental"][key]["data"] or [])
                                        if key in INFO_LABELS else len(records)), "status_counts": dict(Counter(item["status"] for item in records)),
                       "level_counts": dict(Counter(item["level"] for item in records)),
                       "systems": sorted({item["system"] for item in records}),
                       "request_status": request_status}
        gap = next((item["collection_gap"] for item in selected if item.get("collection_gap")), None)
        if gap:
            groups[key]["collection_gap"] = gap
        if key == "todos":
            groups[key]["preview"] = [_todo_preview(item) for item in records[:3]]
    return {"total": len(items), "checked": sum(item["checked"] for item in items),
            "annotated": sum(bool(item["note"].strip()) for item in items), "groups": groups}


def role_person(record, role):
    duty = record["snapshot"]["duty"]
    if not duty:
        return {"name": "获取失败", "source": "值班人员获取失败", "kind": "error"}
    side = duty[role]
    person = next((row for row in side["members"] if member_key(row) == record["picks"].get(role)), side["person"])
    day = datetime.fromisoformat(side["duty_date"])
    label = f"{day.month}月{day.day}日" + ("白班" if side["shift"] == "day_shift" else "晚班")
    if person is None:
        return {"name": "待指定", "source": label + "：" + side["note"], "kind": "pending"}
    team = person.get("teamName") or "未提供岗位"
    post = "A 岗" if team.endswith("A岗") else "调度" if team.endswith("调度") else team
    return {"name": person.get("userName") or "—", "account": person.get("userAccount") or "—",
            "source": label + " " + post, "kind": "ok", "key": member_key(person)}


def role_line(record):
    people = [role_person(record, role) for role in ("outgoing", "incoming")]
    return "交班人：{0[name]}（{0[source]}） → 接班人：{1[name]}（{1[source]}）".format(*people)


def notification_recipients(record):
    if record["phase"].startswith("CONFIRMED"):
        return []
    role = "outgoing" if record["phase"] == "REJECTED" else "incoming"
    selected = role_person(record, role)
    if selected["kind"] != "ok":
        return []
    return [person for person in record["snapshot"]["duty"][role]["members"]
            if member_key(person) == selected["key"]]


def period(record):
    day = datetime.fromisoformat(record["handover_date"])
    current = f"{day.year}年{day.month}月{day.day}日"
    if record["handover"] == "evening":
        return current + " 09:00—21:00（白班）"
    from datetime import timedelta
    previous = day - timedelta(days=1)
    return f"{previous.year}年{previous.month}月{previous.day}日 21:00 至 {current} 09:00（晚班）"


def notice_stage(record):
    if record["phase"] in ("READY", "PENDING_CONFIRM"):
        return "handover-" + str(record["round"])
    return record["phase"].lower() + "-" + str(record["round"])


def notice_record(record):
    if record["phase"] != "DRAFT":
        return record
    # 草稿预览将要发出的交班通知，与随后 submit 的阶段、轮次和修订说明一致。
    return {**record, "phase": "READY", "round": record["round"] + 1,
            "previous_submitted_revision": record["last_submitted_revision"],
            "last_submitted_revision": record["revision"]}


def notice_context(record):
    return f"v{record['revision']}:{notice_stage(notice_record(record))}"


def _with_collection_gap_notice(record, content, *, edited=False):
    gaps = collection_gaps(record)
    if not gaps:
        return content
    heading = "【带缺项交接 · 待核实】"
    prefixes = {key: "• {}采集缺项，进展：".format(LABELS[key]) for key in keys_for(record["handover"])}
    if edited:
        # 编辑器可提交包含原提示的完整正文。重新生成系统行，保留人工正文及换行。
        kept = []
        after_system_line = False
        system_prefixes = tuple(prefixes.values())
        for line in content.splitlines(keepends=True):
            stripped = line.strip()
            if stripped == heading or stripped.startswith(system_prefixes):
                after_system_line = True
                continue
            if stripped or not after_system_line:
                kept.append(line)
            after_system_line = False
        content = "".join(kept)
    lines = [prefixes[gap["key"]] + " ".join(gap["note"].split()) for gap in gaps]
    warning = "\n".join([heading, *lines])
    return warning + "\n\n" + content if content else warning


def edited_notice(record, push_mode):
    content = record.get("notice_edits", {}).get(notice_context(record))
    return notice(record, push_mode) if content is None else _with_collection_gap_notice(record, content, edited=True)


def task_id(record, kind):
    base = f"{record['id']}:v{record['revision']}:{kind}"
    if kind == "notice":
        return base + ":" + notice_stage(record)
    if record.get("paired_round") and record["paired_round"] == record["round"] and record["revision"] == record["last_submitted_revision"]:
        return base + ":handover-" + str(record["round"])
    return base  # 旧版已建图片任务按原标识读取、重试。


def change_summary_lines(values):
    lines, empty = [], []
    for marker, (group, label) in zip(("📋", "⏳", "🔄", "✅", "📌"), GROUPS):
        records = values.get(group, [])
        heading = f"{marker} {label.replace(' / ', '/')} {len(records)} 条"
        if not records:
            empty.append(heading)
            continue
        systems, statuses = Counter(), {}
        for row in records:
            system = " ".join(str(row.get("system") or "").split()) or "系统未提供"
            systems[system] += 1
            if group == "elseList":
                status = " ".join(str(row.get("orderStatus") or "").split()) or "状态未提供"
                statuses.setdefault(system, Counter())[status] += 1
        details = []
        for system, total in sorted(systems.items(), key=lambda item: (-item[1], item[0])):
            detail = f"{system}×{total}"
            if group == "elseList":
                counts = statuses[system]
                states = "、".join(status if len(counts) == 1 else f"{status}×{number}"
                                  for status, number in sorted(counts.items(), key=lambda item: (-item[1], item[0])))
                detail += f"（{states}）"
            details.append(detail)
        lines.append(heading + "：" + "、".join(details) + "｜自动化占比：" + automation_label(statistics(records)))
    if empty:
        lines.append("｜".join(empty))
    return lines


def inspection_notice_lines(records, exceptions):
    if records is None:
        return ["⚠️ 巡检数据获取失败，待核实。"]
    if not records:
        return ["✅ 巡检正常，本次无异常。"]
    lines = [f"❌ 发现异常 {len(records)} 项"]
    # Snapshot item IDs are assigned in source-row order, including when rule names repeat.
    reasons = (item["reason"] for item in exceptions if item["group"] == "inspection")
    for index, row in enumerate(records, 1):
        location = [row.get("system") or "系统未提供", row.get("rule_name") or "规则未提供"]
        if row.get("region"):
            location.append(row["region"])
        lines.append(f"{index}. " + " · ".join(map(str, location)))
        lines.append("异常原因：" + (next(reasons, "") or "未填写"))
    return lines


def notice_date_line(record):
    handover_name = "早上交接" if record["handover"] == "morning" else "晚上交接"
    day = datetime.fromisoformat(record["handover_date"])
    return f"📅 {day.year}年{day.month}月{day.day}日 · {handover_name}"


def notice(record, push_mode):
    record = notice_record(record)
    date_line = notice_date_line(record)
    if record["phase"].startswith("CONFIRMED"):
        receiver = role_person(record, "incoming")["name"]
        return _with_collection_gap_notice(record, "\n".join([
            "【OPS运维团队交接确认通知】", date_line, f"👤 接班人：{receiver}", "✅ 本次接班已确认"
        ]))

    snapshot = record["snapshot"]
    raw = snapshot["raw"]
    heading = [date_line, "🕘 交接时段：" + period(record)]
    for role, label in (("outgoing", "交班人"), ("incoming", "接班人")):
        person = role_person(record, role)
        heading.append(f"👤 {label}：{person['name']}（{person['source']}）")
    markers = []
    if snapshot.get("runtime_mode", "demo" if snapshot.get("source") == "sample" else "production") == "demo":
        markers.append("演示数据，仅供流程预览。")
    if push_mode == "simulated":
        markers.append("模拟推送 · 未发送企业微信。")
    elif push_mode == "wecom-unconfigured" and record["phase"] == "REJECTED":
        markers.append("推送未配置 · 未发送企业微信。")
    suffix = ["", *markers] if markers else []
    count = lambda key: len(rows(snapshot, key)) if key in raw else None
    if record["phase"] == "REJECTED":
        reason = record["rejection"]
        return _with_collection_gap_notice(record, "\n".join([
            "【OPS运维团队交接退回通知】", "⚠️ 本次接班已退回", *heading, "", "退回原因：" + reason["category"],
            "原因说明：", reason["reason"], "请交班人补充或修正后重新推送，接班人需重新核对。", *suffix
        ]))
    alerts, todos = count("alerts"), count("todos")
    todo_total = None if todos is None else todos + len(record["manuals"])
    closed = sum(str(row.get("status") or "").strip() == "已关闭" for row in raw.get("alerts", []))
    alert_lines = (["⚠️ 告警数据获取失败，待核实。"] if alerts is None else
                   [f"告警总数：{alerts} 条", f"✅ 已关闭：{closed} 条", f"⚠️ 未关闭或待核实：{alerts - closed} 条"])
    exceptions = exception_items(record)
    inspection_lines = inspection_notice_lines(raw.get("inspection"), exceptions)
    batch_line, online_lines = notice_lines(snapshot, record["handover"])
    lines = ["【OPS运维团队值班交接简报】", "各位领导、同事：", *heading, "📌 待接班确认",
             "", "【北极星巡检情况】", *inspection_lines, "", "【告警大屏监控】", *alert_lines,
             "", batch_line, "", *online_lines]
    lines.extend(info_notice_lines(snapshot.get("supplemental", {})))
    other_exceptions = [item for item in exceptions if item["group"] != "inspection"]
    if other_exceptions:
        filled = sum(bool(item["reason"].strip()) for item in other_exceptions)
        lines += ["", f"【告警与批次异常原因】已填 {filled} / {len(other_exceptions)} 项"]
        labels = {"alerts": "告警", "batch": "批次"}
        for item in other_exceptions:
            lines.append(f"• {labels[item['group']]} · {item['title']}：{item['reason'] or '未填写'}")
    if record["handover"] == "evening" and "rights" in snapshot.get("supplemental", {}):
        lines.extend(rights_notice_lines(snapshot["supplemental"]["rights"]))
    changes = count("changes")
    if changes is None:
        if any(req.get("key") == "changes" for req in snapshot.get("requests", [])):
            lines += ["", "【变更交接】", "⚠️ 变更数据获取失败，待核实。"]
    else:
        values = raw["changes"] if isinstance(raw["changes"], dict) else {}
        lines += ["", f"【变更交接】共 {changes} 条", *change_summary_lines(values)]
        board = record.get("change_board")
        if board and board.get("total"):
            b = board["buckets"]
            t = board.get("totals") or {}
            lines.append("进度概览：变更 {}｜发布 {}｜已完成 {}｜执行中 {}｜未开始 {}（阻塞/延期 {}）｜自动 {} / 人工 {}".format(
                t.get("change_count", 0), t.get("release_count", 0), t.get("completed_count", 0),
                t.get("in_progress_count", 0), t.get("not_started_count", 0), b.get("risk_blocked", 0),
                t.get("auto_count", 0), t.get("manual_count", 0)))
            if t.get("atom_total"):
                lines.append("原子执行：总计 {}｜已完成 {}｜执行中 {}｜待执行 {}{}".format(
                    t["atom_total"], t["atom_done"], t["atom_running"], t["atom_pending"],
                    "｜失败 {}".format(t["atom_failed"]) if t.get("atom_failed") else ""))
            if t.get("special_focus_count"):
                focus_parts = []
                if t.get("key_org_count"):
                    org_sub = []
                    if t.get("head_office_count"):
                        org_sub.append("总行 {}".format(t["head_office_count"]))
                    if t.get("nucc_count"):
                        org_sub.append("网联 {}".format(t["nucc_count"]))
                    if t.get("unionpay_count"):
                        org_sub.append("银联 {}".format(t["unionpay_count"]))
                    focus_parts.append("涉及机构 {} 单（{}）".format(t["key_org_count"], " / ".join(org_sub)))
                if t.get("db_ddl_count"):
                    focus_parts.append("数据库/大表DDL {} 单{}".format(
                        t["db_ddl_count"],
                        "（大表DDL {}）".format(t["big_table_ddl_count"]) if t.get("big_table_ddl_count") else "",
                    ))
                if t.get("high_privilege_count"):
                    focus_parts.append("涉及高权申请 {} 单".format(t["high_privilege_count"]))
                if focus_parts:
                    lines.append("重点高敏识别：" + "｜".join(focus_parts))
            active_sys = [s for s in board.get("core_systems", []) if s["total_orders"] > 0]
            if active_sys:
                parts = [
                    "{}（变更{}/发布{}，完成{}/执行{}/未启{}，原子{}/{}）".format(
                        s["system"], s["change_count"], s["release_count"], s["completed_count"],
                        s["in_progress_count"], s["not_started_count"], s["atom_done"], s["atom_total"],
                    )
                    for s in active_sys
                ]
                lines.append("分系统统计：" + "；".join(parts))
            for ip in board.get("in_progress_highlights", [])[:3]:
                lines.append("• [推进中] {}（{}）：{}".format(ip["orderId"], ip["system"], ip["current_step_summary"]))
            for ns in board.get("not_started_highlights", [])[:2]:
                lines.append("• [未开始] {}（{}）：{}".format(ns["orderId"], ns["system"], ns["not_started_reason"]))
    controls = record.get("operational_controls")
    if controls and controls.get("active_silences"):
        lines += ["", "【告警屏蔽提醒】"]
        lines.append("生效中：告警屏蔽 {} 项（超期 {}），详见平台告警屏蔽台账。".format(
            controls.get("active_silences", 0), controls.get("overdue_silences", 0)))
    selected_count = len(record.get("brief_item_ids", []))
    brief_scope = f"选定重点 {selected_count} 项" if selected_count else f"前 {min(5, todo_total or 0)} 条摘要"
    lines += ["", "【待办与跟进】", (f"⚠️ 接口待办获取失败；本班补充 {len(record['manuals'])} 项，请先核实完整清单。" if todo_total is None else "待办共 0 项，本次无待办事项。" if not todo_total else f"待办共 {todo_total} 项，简报图片展示{brief_scope}；完整清单见平台，全部事项均需核对承接。")]
    if record["round"] > 1:
        lines.append("交接已重新提交，请以本次通知为准并重新核对。")
    return _with_collection_gap_notice(record, "\n".join(lines + suffix))
