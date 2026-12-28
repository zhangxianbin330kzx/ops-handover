"""维护通告和生产事件。维护按交接日期和结束时间筛选，结果随版本保存。"""
from datetime import datetime, time, timedelta
from html import unescape
import re

from ..errors import IntegrationNoData
from ..text import plain
from .duty import CST

INFO_LABELS = {"maintenance": "维护通告", "alert_events": "生产事件"}
FIELDS = {
    "maintenance": ("informTitle", "startTime", "endTime", "areaContent", "informContent",
                    "informBy", "informDuty", "contactBy", "informRemark", "informId",
                    "status", "reviewStatus", "createTime", "createBy", "updateTime", "updateBy",
                    "reviewComment", "reviewer"),
    "alert_events": ("eventContent", "createTime", "eventLevel", "eventRectification", "eventId"),
}
JIRA_EVENT_FIELDS = ("jiraKey", "startTime", "level", "sprojectKey", "status", "description",
                     "ip/microservice", "summary", "eventSource")


def _maintenance_time(value):
    # 仅完整日期和时分可用于筛选；无时区的现场时间按北京时间解释。
    # 限定 Python 3.7 fromisoformat 支持的格式，避免构建机和现场解析结果不同。
    pattern = r"\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}(?::\d{2}(?:\.\d{3}(?:\d{3})?)?)?(?:Z|[+-]\d{2}:\d{2})?"
    if not isinstance(value, str) or not re.fullmatch(pattern, value.strip()):
        return None
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed.replace(tzinfo=CST) if parsed.tzinfo is None else parsed.astimezone(CST)


def filter_maintenance(module, day, handover, at):
    """早班覆盖当天，晚班延至次日 09:00；已结束的排除，时间不明的保留核实。"""
    if not module or module["status"] != "ok":
        return module
    beginning = datetime.combine(day, time.min).replace(tzinfo=CST)
    ending = beginning + timedelta(days=1, hours=9 if handover == "evening" else 0)

    def keep(row):
        start, end = _maintenance_time(row.get("startTime")), _maintenance_time(row.get("endTime"))
        if start is None or end is None or end <= start:
            return True
        return start < ending and end > beginning and end > at

    return dict(module, data=[row for row in module["data"] if keep(row)])


def snippet(value, limit):
    value = " ".join(value.split())
    return value if len(value) <= limit else value[:limit - 1] + "…"


def event_title(content):
    # 仅识别接口中的参数起点，保留普通标题里的比较符号（例如 CPU > 90%）。
    content = unescape(content)
    prefix = re.split(r"\s*>\s*happen_time\s*[(（]", content, maxsplit=1)[0].strip()
    if prefix and prefix != content.strip():
        return " ".join(prefix.split())[:31] + "…"
    return snippet(content, 32)


def short_time(value):
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}(?::\d{2})?", value):
        return value[:16].replace("T", " ")
    return snippet(value, 32) or "时间未提供"


def validate_info(key, value):
    if value is None:
        raise IntegrationNoData("接口尚无结果")
    if not isinstance(value, list):
        raise ValueError("expected a list")
    result = []
    for source in value:
        if not isinstance(source, dict):
            raise ValueError("expected a row")
        row = {}
        jira_event = key == "alert_events" and "jiraKey" in source
        for name in (JIRA_EVENT_FIELDS if jira_event else FIELDS[key]):
            field = source.get(name)
            if field is None:
                field = ""
            if not jira_event and type(field) is int and name in ("informId", "eventId", "status", "reviewStatus"):
                field = str(field)
            if not isinstance(field, str):
                raise ValueError("invalid " + name)
            if name in ("eventRectification", "informContent", "areaContent", "description", "summary"):
                field = plain(field)
            row[name] = field.strip()
        if jira_event:
            if not row["jiraKey"]:
                raise ValueError("missing jiraKey")
            display = {name: text or "未提供" for name, text in row.items()}
            row["summary_line"] = "{jiraKey}｜{sprojectKey}｜{status}".format_map(display)
            row["push_lines"] = [
                "事件单号：{jiraKey}｜发生时间：{startTime}".format_map(display),
                "事件类型：{level}｜系统：{sprojectKey}｜状态：{status}".format_map(display),
            ]
            result.append(row)
            continue
        title = row["informTitle" if key == "maintenance" else "eventContent"]
        if not title:
            raise ValueError("missing title")
        if key == "maintenance":
            start, end = short_time(row["startTime"]), short_time(row["endTime"])
            if len(start) == 16 and start[:11] == end[:11] and len(end) == 16:
                end = end[11:]
            row["summary_line"] = start + " 至 " + end + "｜" + snippet(title, 48)
            row["impact_preview"] = snippet(row["areaContent"], 64)
        else:
            category = snippet(row["eventLevel"], 16) or "类别未提供"
            row["summary_line"] = short_time(row["createTime"]) + "｜" + category + "｜" + event_title(title)
        result.append(row)
    return result


def overview_preview(key, row):
    """概览保留可读摘要；正文仍按版本在详情中读取。也适用于已有快照。"""
    status = category = reference = system = ""
    if key == "maintenance":
        title = row.get("informTitle") or row.get("summary_line", "")
        start, end = short_time(row.get("startTime", "")), short_time(row.get("endTime", ""))
        meta = start + " 至 " + end
        preview_time = start + " 至 " + (end[11:] if len(start) == len(end) == 16 and start[:11] == end[:11] else end)
        reference = row.get("informId") or ""
        detail = row.get("areaContent") or row.get("impact_preview", "")
    elif row.get("jiraKey"):
        title = row.get("summary") or row.get("description") or row["jiraKey"]
        meta = " · ".join(value for value in (row["jiraKey"], row.get("sprojectKey"), row.get("status"),
                                             short_time(row.get("startTime", ""))) if value)
        status, category = row.get("status") or "", row.get("level") or ""
        reference, system = row["jiraKey"], row.get("sprojectKey") or ""
        preview_time = short_time(row.get("startTime", ""))
        detail = row.get("description", "") if row.get("summary") else ""
    else:
        title = event_title(row.get("eventContent", "")) or row.get("summary_line", "")
        meta = " · ".join(value for value in (short_time(row.get("createTime", "")), row.get("eventLevel")) if value)
        category, reference = row.get("eventLevel") or "", row.get("eventId") or ""
        preview_time = short_time(row.get("createTime", ""))
        detail = row.get("eventRectification", "")
    return {**{field: snippet(row[field], 140) for field in ("summary_line", "impact_preview") if field in row},
            "preview_title": snippet(title, 80), "preview_meta": snippet(meta, 140),
            "preview_detail": snippet(detail, 120), "preview_status": snippet(status, 32),
            "preview_category": snippet(category, 32), "preview_time": snippet(preview_time, 80),
            "preview_reference": snippet(reference, 64), "preview_system": snippet(system, 48)}


def compact_info(sources):
    result = dict(sources)
    for key in INFO_LABELS:
        module = sources.get(key)
        if module and module["status"] == "ok" and module["data"]:
            rows = module["data"]
            preview = [overview_preview(key, row) for row in rows[:2]]
            result[key] = dict(module, data=preview, row_count=len(rows))
    return result


def info_notice_lines(sources):
    lines = []
    for key, label in INFO_LABELS.items():
        if key not in sources:  # 旧版本没采集这两类数据，保留其历史口径。
            continue
        module = sources[key]
        lines.extend(("", "【" + label + "】"))
        if module["status"] != "ok":
            warning = module["message"]
            lines.append("⚠️ " + warning + ("" if "待核实" in warning else "，待核实"))
            continue
        rows = module["data"]
        if not rows:
            lines.append("本次无" + label)
            continue
        lines.append("共 {} 条".format(len(rows)))
        for row in rows[:3]:
            if key == "alert_events" and "push_lines" in row:
                # 旧快照第三项是事件描述，新通知只展示前两项。
                lines.extend(row["push_lines"][:2])
                continue
            lines.append(row["summary_line"])
            if row.get("impact_preview"):
                lines.append("影响：" + row["impact_preview"])
        if len(rows) > 3:
            lines.append("另有 {} 条，见平台。".format(len(rows) - 3))
    return lines
