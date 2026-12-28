"""非必核对信息的内部展示契约；未接入不得用演示值填补。"""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import datetime, time, timedelta
from decimal import Decimal
from functools import partial
import re
from time import monotonic

from .. import diagnostics
from ..errors import IntegrationNoData, IntegrationNotConfigured
from .duty import CST
from .handover_info import INFO_LABELS, validate_info
from .rights import LABEL as RIGHTS_LABEL, validate_rights

LABELS = {"rights": RIGHTS_LABEL, "online": "交易流量监控", "batch": "批次监控", **INFO_LABELS}
MAX_SAFE_INTEGER = 2 ** 53 - 1
BATCH_NOTICE_BYTES = 1800
BATCH_ISSUE_TYPES = (("failed", "失败"), ("overdue_start", "逾期未开始"), ("overdue_end", "逾期未结束"))
# Match ECMAScript whitespace used by web/src/domain/batch.js, including BOM.
_BATCH_WHITESPACE = "\t\n\v\f\r \u00a0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a\u2028\u2029\u202f\u205f\u3000\ufeff"
_BATCH_SPACE = "[" + _BATCH_WHITESPACE + "]"


def parse_batch_abnormal_detail(value=""):
    """Keep recognized categories, duplicate names and unknown headings aligned with the UI."""
    headings = list(re.finditer(r"(?:^|" + _BATCH_SPACE + r")(失败|逾期未开始|逾期未结束)" + _BATCH_SPACE + r"*[:：]", value))
    if not headings:
        return {"groups": [], "hasUnparsed": bool(value.strip(_BATCH_WHITESPACE))}
    names = {}
    unparsed = bool(value[:headings[0].start()].strip(_BATCH_WHITESPACE))
    for index, heading in enumerate(headings):
        body = value[heading.end():headings[index + 1].start() if index + 1 < len(headings) else len(value)]
        unknown = re.search(r"(?:^|" + _BATCH_SPACE + ")[^" + _BATCH_WHITESPACE + "]+" + _BATCH_SPACE + r"*[:：]", body)
        if unknown:
            unparsed, body = True, body[:unknown.start()]
        category = names.setdefault(heading.group(1), {})
        for name in re.split(_BATCH_SPACE + "+", body.strip(_BATCH_WHITESPACE)):
            if name:
                category[name] = None
    return {"groups": [{"key": key, "label": label, "batches": list(names[label]), "count": len(names[label])}
                       for key, label in BATCH_ISSUE_TYPES if label in names], "hasUnparsed": unparsed}


def _batch_notice_text(value, limit):
    text = " ".join(value.split())
    return text if len(text) <= limit else text[:limit - 1] + "…"


def _batch_notice_lines(title, rows):
    plain = [title]
    for row in rows:
        marker = "✅" if row["job_remains"] == 0 else "⏳"
        plain.append(f"{marker} {row['system']}-{row['region']}：剩余批次：{row['job_remains']}｜无异常")
    plain.append("忽略批次：无")
    if len(rows) <= 12 and not any(row["is_abnormal"] or row["ignore_detail"].strip() or
                                   row.get("abnormal_detail", "").strip(_BATCH_WHITESPACE) for row in rows):
        if len("\n".join(plain).encode("utf-8")) <= BATCH_NOTICE_BYTES:
            return plain

    parsed = []
    totals = {key: 0 for key, _ in BATCH_ISSUE_TYPES}
    for row in rows:
        detail = parse_batch_abnormal_detail(row.get("abnormal_detail", ""))
        groups = {group["key"]: group for group in detail["groups"]}
        pending = (detail["hasUnparsed"] or any(not group["count"] for group in groups.values()) or
                   (row["is_abnormal"] and not groups) or (not row["is_abnormal"] and bool(groups or detail["hasUnparsed"])))
        for key, group in groups.items():
            totals[key] += group["count"]
        parsed.append((row, detail, groups, pending))
    lines = [title, "共 {} 组｜异常 {} 组｜未完成 {} 组｜剩余批次 {}".format(
        len(rows), sum(row["is_abnormal"] for row in rows), sum(row["job_remains"] > 0 for row in rows),
        sum(row["job_remains"] for row in rows))]
    identified = ["{} {}".format(label, totals[key]) for key, label in BATCH_ISSUE_TYPES if totals[key]]
    if identified:
        lines.append("已识别：" + "｜".join(identified))
    pending_count = sum(bool(item[3]) for item in parsed)
    if pending_count:
        lines.append("描述待核实：{} 组；上述分类数量仅含已识别单号。".format(pending_count))
    parsed.sort(key=lambda item: (not item[0]["is_abnormal"], not (item[2] or item[3])))

    def footer(shown):
        return ("另有 {} 组未展开；".format(len(rows) - shown) if len(rows) > shown else "") + "完整名单及原文见平台。"

    selected = []
    for row, detail, groups, pending in parsed[:12]:
        identity = _batch_notice_text(row["system"], 20) + "-" + _batch_notice_text(row["region"], 20)
        marker = "✅" if row["job_remains"] == 0 else "⏳"
        line = f"{marker} {identity}：剩余批次：{row['job_remains']}"
        if row["is_abnormal"]:
            line += "｜❌ 有异常"
        elif not groups and not pending:
            line += "｜无异常"
        for key, label in BATCH_ISSUE_TYPES:
            group = groups.get(key)
            if group:
                line += "｜{} {}".format(label, group["count"] or "待核实")
        line += "｜忽略：" + ("有" if row["ignore_detail"].strip() else "无")
        if pending:
            line += "｜描述待核实"
        if not row["is_abnormal"] and (groups or detail["hasUnparsed"]):
            line += "｜状态与描述不一致"
        if len("\n".join(lines + [line, footer(len(selected) + 1)]).encode("utf-8")) > BATCH_NOTICE_BYTES:
            break
        lines.append(line)
        selected.append((identity, row, groups, pending))
    return lines + [footer(len(selected))]


def unavailable(key, status="unconfigured", source="upstream"):
    message = {"unconfigured": "接口未接入", "no_data": "暂无可用数据，待核实",
               "error": "数据获取失败，请核实接口及返回结构"}[status]
    return {"status": status, "source": source, "message": LABELS[key] + "：" + message, "data": None}


def demo_supplemental(handover, *, legacy=False):
    online = [
        {"code": code, "name": name, "east": east, "west": west, "autoSwitch": None if legacy else auto_switch}
        for code, name, east, west, auto_switch in [("ORDER", "订单系统", 60.0, 40.0, True), ("USER", "用户系统", 55.0, 45.0, False),
                                       ("INVENTORY", "库存系统", 50.0, 50.0, True), ("PAYMENT", "支付系统", 65.0, 35.0, None)]
    ]
    if not legacy:
        # 新增系统名单尚未接入，演示专用占位用于验证九系统布局。
        online.extend([
            {"code": "DEMO05", "name": "新增系统 5（演示）", "autoSwitch": True,
             "flows": [{"room": "机房A", "percent": 70}, {"room": "机房B", "percent": 30}]},
            {"code": "DEMO06", "name": "新增系统 6（演示）", "autoSwitch": False,
             "flows": [{"room": "机房A", "percent": 50}, {"room": "机房B", "percent": 30}, {"room": "机房C", "percent": 20}]},
            {"code": "DEMO07", "name": "新增系统 7（演示）", "autoSwitch": True,
             "flows": [{"room": "机房A", "percent": 0}, {"room": "机房B", "percent": 100}]},
            {"code": "DEMO08", "name": "新增系统 8（演示）", "autoSwitch": None, "flows": []},
            {"code": "DEMO09", "name": "新增系统 9（演示）", "autoSwitch": True,
             "flows": [{"room": "机房A", "percent": None}, {"room": "机房B", "percent": None}]},
        ])
    batch = [
        {"system": "USER", "region": "ROOM_A", "is_abnormal": False, "job_remains": 398, "ignore_detail": ""},
        {"system": "ORDER", "region": "ROOM_A", "is_abnormal": True, "job_remains": 116, "ignore_detail": "",
         "abnormal_detail": "失败:EXAMPLE-BATCH-001 EXAMPLE-BATCH-002 逾期未开始:EXAMPLE-BATCH-003 逾期未结束:EXAMPLE-BATCH-004"},
        {"system": "INVENTORY", "region": "ROOM_A", "is_abnormal": False, "job_remains": 121,
         "ignore_detail": "EXAMPLE-BATCH-IGNORE-001：维护窗口内忽略告警。\n请按既有登记继续观察。"},
        {"system": "INVENTORY", "region": "ROOM_B", "is_abnormal": False, "job_remains": 0, "ignore_detail": ""},
        {"system": "INVENTORY", "region": "ROOM_C", "is_abnormal": True, "job_remains": 0, "ignore_detail": ""},
    ]
    result = {"online": {"status": "ok", "source": "sample", "message": "演示流量与自动切换状态", "data": online},
              "batch": {"status": "ok", "source": "sample", "message": "演示批次监控", "data": batch}}
    if not legacy:
        samples = {"maintenance": [{"informTitle": "示例网络维护", "startTime": "2026-11-06 11:00:00",
                                    "endTime": "2026-11-06 18:00:00", "areaContent": "示例接入服务可能短暂中断"}],
                   "alert_events": [{"jiraKey": "INC-DEMO-001", "level": "故障告警", "sprojectKey": "DEMO",
                                     "startTime": "2026-11-03 08:00:00", "status": "事件恢复",
                                     "description": "示例磁盘读延迟已恢复。", "summary": "演示事件通报。",
                                     "ip/microservice": "demo-storage", "eventSource": "监控发现"}]}
        for key, rows in samples.items():
            result[key] = {"status": "ok", "source": "sample", "message": "演示数据", "data": validate_info(key, rows)}
        if handover == "evening":
            sample = {"db_rightsApply_orders": ["EXAMPLE-DB-{:04}".format(i) for i in range(1, 8)],
                      "sys_rightApply_orderCount": {"ACT": 3, "AUTH": 5, "DASP": 3}}
            result["rights"] = {"status": "ok", "source": "sample", "message": "演示数据", "data": validate_rights(sample)}
    return result


def _text(value, *, limit=2000):
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise ValueError("invalid display text")
    return value.strip()


def _percent(value, allow_text=False):
    if value is None:
        return None
    if allow_text and isinstance(value, str):
        text = value.strip()
        if not re.fullmatch(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)", text):
            raise ValueError("percentage must be decimal")
        number = Decimal(text)
        if 0 <= number <= 100:
            return float(number)
    elif type(value) in (int, float) and 0 <= value <= 100:
        return value
    raise ValueError("percentage must be between 0 and 100 or null")


def _flows(pairs):
    result, seen = [], set()
    for key, value in pairs:
        room = _text(key, limit=200)
        if room in seen:
            raise ValueError("duplicate room")
        seen.add(room)
        result.append({"room": room, "percent": _percent(value, allow_text=True)})
    return result


def validate_online(value):
    if value is None or value == [] or value == {}:
        raise IntegrationNoData("交易流量监控尚无数据")
    if not isinstance(value, (list, dict)) or len(value) > 200:
        raise ValueError("online must be systems keyed by code or a list")
    keyed = isinstance(value, dict)
    result, seen = [], set()
    for key, row in value.items() if keyed else enumerate(value):
        if not isinstance(row, dict):
            raise ValueError("online row must be an object")
        code = _text(key if keyed else row.get("code"), limit=100)
        if code in seen:
            raise ValueError("duplicate system code")
        seen.add(code)
        item = {"code": code, "name": _text(row.get("system_name" if keyed else "name"), limit=200)}
        if keyed:
            # 现场返回每个系统自己的机房键；没有流量字段不代表 0%。
            item["flows"] = _flows((room, share) for room, share in row.items() if room not in ("system_name", "autoSwitch"))
        elif "flows" in row:
            flows = row["flows"]
            if not isinstance(flows, list) or not all(isinstance(flow, dict) and "percent" in flow for flow in flows):
                raise ValueError("flows must contain room and percent")
            item["flows"] = _flows((flow.get("room"), flow["percent"]) for flow in flows)
        else:
            # 旧适配器继续返回原 east/west 字段；不把任意两间机房猜成东西机房。
            item.update((site, _percent(row.get(site))) for site in ("east", "west"))
        switch = row.get("autoSwitch")
        if switch is not None and not isinstance(switch, bool):
            raise ValueError("switch must be a boolean or null")
        item["autoSwitch"] = switch
        result.append(item)
    return result


def validate_batch(value):
    if value is None or value == []:
        raise IntegrationNoData("批次监控尚无数据")
    if isinstance(value, dict):
        # Keep the existing summary contract for integrations and saved records.
        details = value.get("details", [])
        if not isinstance(details, list) or len(details) > 100:
            raise ValueError("batch details must be a list")
        return {"summary": _text(value.get("summary")), "details": [_text(item) for item in details]}
    if not isinstance(value, list) or len(value) > 200:
        raise ValueError("batch must be a list")
    result, seen, total = [], set(), 0
    for row in value:
        if not isinstance(row, dict):
            raise ValueError("batch row must be an object")
        system, region = row.get("system"), row.get("region")
        if not isinstance(system, str) or not isinstance(region, str):
            raise ValueError("batch system and region must be strings")
        system, region = _text(system.strip(), limit=100), _text(region.strip(), limit=100)
        if (system, region) in seen:
            raise ValueError("duplicate batch system and region")
        seen.add((system, region))
        abnormal, remaining, ignored = row.get("is_abnormal"), row.get("job_remains"), row.get("ignore_detail")
        description = row.get("abnormal_detail", "")
        if not isinstance(abnormal, bool):
            raise ValueError("batch abnormal flag must be a boolean")
        if type(remaining) is not int or not 0 <= remaining <= MAX_SAFE_INTEGER:
            raise ValueError("batch remaining count must be a nonnegative safe integer")
        if not isinstance(ignored, str):
            raise ValueError("batch ignored details must be a string")
        if not isinstance(description, str):
            raise ValueError("batch abnormal details must be a string")
        total += remaining
        if total > MAX_SAFE_INTEGER:
            raise ValueError("batch remaining total exceeds safe integer range")
        result.append({"system": system, "region": region, "is_abnormal": abnormal,
                       "job_remains": remaining, "ignore_detail": ignored, "abnormal_detail": description})
    return result


def supplemental_time_window(key, day, handover):
    prev_day = day - timedelta(days=1)
    next_day = day + timedelta(days=1)
    if key == "maintenance":
        if handover == "evening":
            return {"label": "有效维护窗：{} 00:00 — {} 09:00（不含已结束）".format(day.strftime("%m-%d"), next_day.strftime("%m-%d"))}
        return {"label": "有效维护窗：{} 当日未结束维护".format(day.strftime("%m-%d"))}
    if key == "alert_events":
        if handover == "morning":
            return {"label": "晚班窗口：{} 21:00 — {} 09:00".format(prev_day.strftime("%m-%d"), day.strftime("%m-%d"))}
        return {"label": "白班窗口：{} 09:00 — {} 21:00".format(day.strftime("%m-%d"), day.strftime("%m-%d"))}
    if key == "rights":
        return {"label": "{} 晚班高权工单与分系统统计".format(day.strftime("%m-%d"))}
    if key == "batch":
        return {"label": "实时批次监控快照（{}）".format("早班" if handover == "morning" else "晚班")}
    return {"label": "实时机房交易流量与自动切换状态"}


def collect_single_supplemental(mode, key, day, handover):
    """Collect a single supplemental module for targeted retry (C4)."""
    window = supplemental_time_window(key, day, handover)
    if mode == "demo":
        demo = demo_supplemental(handover)
        if key not in demo:
            return dict(unavailable(key, "no_data", "sample"), time_window=window)
        return dict(demo[key], time_window=window)
    if mode != "production":
        raise ValueError("unknown runtime mode")
    from backend import site_adapters
    validators = {
        "online": validate_online,
        "batch": validate_batch,
        "rights": validate_rights,
        "maintenance": partial(validate_info, "maintenance"),
        "alert_events": partial(validate_info, "alert_events"),
    }
    validator = validators.get(key)
    adapter = getattr(site_adapters, "collect_" + key, None)
    if adapter is None or validator is None:
        return dict(unavailable(key), time_window=window)
    started = monotonic()
    try:
        data = validator(adapter(day, handover))
        diagnostics.emit("supplemental_collect_ok", channel="collection", module=key, source="upstream",
                         status="ok", elapsed_ms=round((monotonic() - started) * 1000))
        return {"status": "ok", "source": "upstream", "message": "已采集", "data": data, "time_window": window}
    except IntegrationNotConfigured:
        status, exc_type = "unconfigured", "IntegrationNotConfigured"
    except IntegrationNoData:
        status, exc_type = "no_data", "IntegrationNoData"
    except Exception as error:
        status, exc_type = "error", type(error).__name__
    diagnostics.emit("supplemental_collect_failed", channel="collection", module=key, source="upstream",
                     status=status, exception_type=exc_type, elapsed_ms=round((monotonic() - started) * 1000))
    return dict(unavailable(key, status), time_window=window)


def collect_supplemental(mode, day, handover):
    if mode == "demo":
        data = demo_supplemental(handover)
        return {key: dict(val, time_window=supplemental_time_window(key, day, handover)) for key, val in data.items()}
    if mode != "production":
        raise ValueError("unknown runtime mode")
    # 新查询与现有补充采集重叠执行；原有流量、批次接口仍在调用线程中执行。
    with ThreadPoolExecutor(max_workers=3 if handover == "evening" else 2) as pool:
        future = {key: pool.submit(collect_single_supplemental, mode, key, day, handover) for key in INFO_LABELS}
        if handover == "evening":
            future["rights"] = pool.submit(collect_single_supplemental, mode, "rights", day, handover)
        result = {
            "online": collect_single_supplemental(mode, "online", day, handover),
            "batch": collect_single_supplemental(mode, "batch", day, handover),
        }
        result.update({key: task.result() for key, task in future.items()})
    return result


def effective_supplemental(snapshot, handover):
    """只对明确标识为旧演示快照的数据补演示信息；未知来源一律待接入。"""
    saved = snapshot.get("supplemental")
    if isinstance(saved, dict):
        return {key: deepcopy(saved.get(key) or unavailable(key)) for key in LABELS
                if key in ("online", "batch") or key in saved and (key != "rights" or handover == "evening")}
    if snapshot.get("runtime_mode") == "demo" or ("runtime_mode" not in snapshot and snapshot.get("source") == "sample"):
        return demo_supplemental(handover, legacy=True)
    return {key: unavailable(key) for key in ("online", "batch")}


def notice_lines(snapshot, handover):
    values = effective_supplemental(snapshot, handover)
    batch, online = values["batch"], values["online"]
    demo = "（演示）" if batch["source"] == "sample" else ""
    batch_lines = ["【批次监控" + demo + "】"]
    if batch["status"] != "ok":
        batch_lines.append("⚠️ " + batch["message"] + "；批次状态待核实。")
    elif isinstance(batch["data"], list):
        batch_lines = _batch_notice_lines(batch_lines[0], batch["data"])
    else:
        batch_lines += [batch["data"]["summary"], *batch["data"].get("details", [])]
    title = "【交易流量监控" + ("（演示）" if online["source"] == "sample" else "") + "】"
    lines = [title]
    if online["status"] != "ok":
        lines.append("⚠️ " + online["message"] + "；自动切换状态待核实。")
    elif not online["data"]:
        lines.append("流量及自动切换状态待核实")
    else:
        closed, unknown = [], []
        for row in online["data"]:
            code = row["code"]
            flows = row.get("flows")
            if flows is None:
                flows = [{"room": "机房A", "percent": row.get("east")}, {"room": "机房B", "percent": row.get("west")}]
            parts = []
            for flow in flows:
                share = flow["percent"]
                label = "未提供" if share is None else f"{int(share) if share == int(share) else share}%"
                parts.append(f"{flow['room']} {label}")
            lines.append(code + "：" + (" / ".join(parts) or "流量占比未提供"))
            if row["autoSwitch"] is False:
                closed.append(code)
            elif row["autoSwitch"] is None:
                unknown.append(code)
        switch = []
        if closed:
            switch.append("已关闭 " + "、".join(closed))
        if unknown:
            switch.append("待核实 " + "、".join(unknown))
        lines.append("自动切换：" + ("；".join(switch) if switch else "全部开启"))
    return "\n".join(batch_lines), lines
