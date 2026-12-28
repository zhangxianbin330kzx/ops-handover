"""从完整保存快照构造只读助手上下文；计数不依赖截断后的证据。"""
from collections import Counter

from . import domain
from .integrations.handover_info import INFO_LABELS
from .text import plain

MAX_EVIDENCE = 60
MAX_TEXT = 480
MAX_CATEGORIES = 60


class Projection:
    def __init__(self):
        self.truncated = False

    def text(self, value):
        if value is None:
            return None
        if not isinstance(value, (str, int, float, bool)):
            return None
        value = plain(value)
        if len(value) > MAX_TEXT:
            self.truncated = True
            return value[:MAX_TEXT - 1] + "…"
        return value

    def distribution(self, target, name, counts):
        if counts is None:
            target[name] = None
            return
        entries = sorted(counts.items(), key=lambda pair: (-pair[1], str(pair[0])))
        shown = Counter()
        for label, count in entries[:MAX_CATEGORIES]:
            shown[self.text(label)] += count
        target[name] = dict(shown)
        omitted = entries[MAX_CATEGORIES:]
        if omitted:
            self.truncated = True
            target[name + "_omitted_categories"] = len(omitted)
            target[name + "_omitted_records"] = sum(count for _, count in omitted)

    def evidence(self, values):
        # Only caller-selected scalar fields cross the model boundary.
        return {key: (value if key == "flows" else self.text(value) if isinstance(value, str) else
                      value if value is None or type(value) in (int, float, bool) else None)
                for key, value in values.items()}


def _label(value):
    return str(value).strip() if value is not None and str(value).strip() else "未提供"


def _counts(rows, field):
    return Counter(_label(row.get(field)) for row in rows)


def _available(module):
    return module.get("status") == "ok" and module.get("data") is not None


def _safe_item_labels(items):
    # Core source rows permit arbitrary fields. Do not preserve a dict/list that
    # domain's display projection stringified inside a title, status or system.
    fields = {
        "inspection": {"system": ("system",), "status": ("analyse_status",), "time": ("check_time",), "title": ("system", "rule_name")},
        "alerts": {"system": ("sproject",), "status": ("status",), "time": ("createTime",), "title": ("alertKey", "sproject", "level", "status")},
        "changes": {"system": ("system",), "status": ("orderStatus",), "time": ("beginTime", "endTime"), "title": ("orderId", "system", "orderStatus")},
        "todos": {"status": ("jira_status", "status"), "time": ("handover_time",), "title": ("jira_key",)},
    }
    for item in items:
        if item["manual_id"]:
            continue
        for target, names in fields.get(item["key"], {}).items():
            if any(item["raw"].get(name) is not None and not isinstance(item["raw"][name], (str, int, float, bool)) for name in names):
                item[target] = "事项字段格式待核实" if target == "title" else "未提供"


def build_context(record):
    """Accept an undecorated store record, without modifying it or reading external state."""
    projection = Projection()
    snapshot = record["snapshot"]
    supplemental = snapshot.get("supplemental", {})
    items = domain.listed_items(record)
    _safe_item_labels(items)
    summary = domain.item_summary(record, items)
    exceptions = domain.exception_items(record)
    reasons = {item["id"]: item for item in exceptions}
    requests = {item["key"]: item for item in snapshot["requests"]}
    people = {}
    for role in ("outgoing", "incoming"):
        person = domain.role_person(record, role)
        side = (snapshot.get("duty") or {}).get(role, {})
        people[role] = {"name": projection.text(person["name"]), "source": projection.text(person["source"]),
                        "date": projection.text(side.get("duty_date")), "shift": projection.text(side.get("shift")),
                        "kind": person["kind"]}

    modules = {}
    for key, group in summary["groups"].items():
        source = supplemental.get(key, requests.get(key, {}))
        ready = source.get("status") == "ok"
        selected = [item for item in items if item["key"] == key and not item["id"].endswith("-empty")]
        module = {"request_status": projection.text(source.get("status")), "source": projection.text(source.get("source")),
                  "record_total": group["record_total"] if ready else None,
                  "review_total": group["total"], "checked": group["checked"],
                  "unchecked": group["total"] - group["checked"]}
        if key == "todos":
            module["manual_total"] = sum(bool(item["manual_id"]) for item in selected)
        rows = source.get("data") if key in INFO_LABELS else selected
        projection.distribution(module, "status_counts", _counts(rows, "status") if ready else None)
        projection.distribution(module, "system_counts", _counts(rows, "sprojectKey" if key in INFO_LABELS else "system") if ready else None)
        modules[key] = module

    batch = supplemental.get("batch", {})
    batch_rows = batch.get("data") if _available(batch) and isinstance(batch["data"], list) else None
    batch_facts = {"request_status": projection.text(batch.get("status")),
                   "record_total": len(batch_rows) if batch_rows is not None else None,
                   "abnormal_count": (sum(row["is_abnormal"] for row in batch_rows)
                                      if batch_rows is not None and all(type(row.get("is_abnormal")) is bool for row in batch_rows) else None),
                   "remaining_jobs": (sum(row["job_remains"] for row in batch_rows)
                                      if batch_rows is not None and all(type(row.get("job_remains")) is int for row in batch_rows) else None)}
    if "batch" in modules:
        modules["batch"]["record_total"] = batch_facts["record_total"]
        projection.distribution(modules["batch"], "status_counts", Counter(
            "异常" if row.get("is_abnormal") is True else "正常" if row.get("is_abnormal") is False else "未提供"
            for row in batch_rows) if batch_rows is not None else None)
        projection.distribution(modules["batch"], "system_counts", _counts(batch_rows, "system") if batch_rows is not None else None)

    online = supplemental.get("online", {})
    online_rows = online.get("data") if _available(online) else None
    online_facts = {"request_status": projection.text(online.get("status")),
                    "record_total": len(online_rows) if online_rows is not None else None}
    projection.distribution(online_facts, "switch_counts", Counter(
        "启用" if row.get("autoSwitch") is True else "停用" if row.get("autoSwitch") is False else "未知"
        for row in online_rows) if online_rows is not None else None)
    modules["online"] = {"request_status": online_facts["request_status"], "source": projection.text(online.get("source")),
                         "record_total": online_facts["record_total"], "review_total": 0, "checked": 0, "unchecked": 0,
                         "status_counts": None}
    projection.distribution(modules["online"], "system_counts", _counts(online_rows, "code") if online_rows is not None else None)

    rights = supplemental.get("rights", {})
    rights_data = rights.get("data") if _available(rights) else None
    rights_facts = {"request_status": projection.text(rights.get("status")),
                    "order_total": len(rights_data["orders"]) if rights_data is not None else None,
                    "system_total": len(rights_data["systems"]) if rights_data is not None else None,
                    "system_count_basis": "分系统权限申请数量，与高权工单清单分别统计"}
    projection.distribution(rights_facts, "system_counts", rights_data["systems"] if rights_data is not None else None)
    if "rights" in modules:
        modules["rights"].update(record_total=rights_facts["order_total"], status_counts=None, system_counts=None)

    candidates = []

    def add(values):
        priority = 0 if values.get("reason_required") else 1 if values.get("checked") is False else 2
        candidates.append((priority, len(candidates), values))

    for item in items:
        key = item["key"]
        if key == "batch" or key in INFO_LABELS:
            continue
        exception = reasons.get(item["id"])
        raw = item["raw"]
        field = {"inspection": "check_result", "alerts": "summary", "todos": "note" if item["manual_id"] else "handover_content"}.get(key)
        add({"id": item["id"], "module": key, "title": item["title"], "system": item["system"],
             "status": item["status"] if key != "rights" else None, "time": item["time"],
             "request_status": modules[key]["request_status"], "checked": item["checked"],
             "note": item["note"], "reason_required": bool(exception),
             "reason": exception["reason"] if exception else None,
             "content": raw.get(field) if field else None})

    batch_exceptions = iter(item for item in exceptions if item["group"] == "batch")
    if batch_rows is not None:
        for index, row in enumerate(batch_rows, 1):
            exception = next(batch_exceptions) if row.get("is_abnormal") is True else None
            add({"id": exception["id"] if exception else "batch-row-{}".format(index), "module": "batch",
                 "title": row["system"] + " · " + row["region"], "system": row["system"], "region": row["region"],
                 "is_abnormal": row.get("is_abnormal"), "remaining_jobs": row.get("job_remains"),
                 "abnormal_detail": row.get("abnormal_detail"), "ignore_detail": row.get("ignore_detail"),
                 "reason_required": bool(exception), "reason": exception["reason"] if exception else None,
                 "check_id": "batch-review", "checked": record["checks"].get("batch-review") is True})
    else:
        data = batch.get("data") if _available(batch) else None
        add({"id": "batch-review", "module": "batch", "title": "批次监控", "request_status": batch.get("status"),
             "content": "\n".join([data["summary"], *data.get("details", [])]) if isinstance(data, dict) else None,
             "checked": record["checks"].get("batch-review") is True})

    for index, row in enumerate(online_rows or [], 1):
        flows = row.get("flows")
        if flows is None:
            flows = [{"room": room, "percent": row.get(room)} for room in ("east", "west")]
        add({"id": "online-{}".format(index), "module": "online", "title": row["name"], "system": row["code"],
             "auto_switch": row.get("autoSwitch"), "flows": [{"room": projection.text(flow["room"]),
                 "percent": flow.get("percent") if type(flow.get("percent")) in (int, float) else None}
                 for flow in flows[:MAX_CATEGORIES]], "flows_omitted": max(0, len(flows) - MAX_CATEGORIES)})
        if len(flows) > MAX_CATEGORIES:
            projection.truncated = True

    for key in INFO_LABELS:
        module = supplemental.get(key, {})
        if not _available(module):
            continue
        for index, row in enumerate(module["data"], 1):
            fields = ("informContent", "areaContent") if key == "maintenance" else ("eventContent", "eventRectification", "description", "summary")
            add({"id": "{}-row-{}".format(key, index), "module": key,
                 "title": row.get("informTitle") or row.get("jiraKey") or row.get("eventContent") or INFO_LABELS[key],
                 "status": row.get("status"), "system": row.get("sprojectKey"), "time": row.get("startTime") or row.get("createTime"),
                 "content": "\n".join(row[field] for field in fields if row.get(field)),
                 "check_id": key + "-review", "checked": record["checks"].get(key + "-review") is True})

    candidates.sort(key=lambda entry: entry[:2])
    evidence = [projection.evidence(values) for _, _, values in candidates[:MAX_EVIDENCE]]
    if len(candidates) > MAX_EVIDENCE:
        projection.truncated = True
    exception_coverage = (all(requests.get(key, {}).get("status") == "ok" and
                              isinstance(snapshot["raw"].get(key), list) for key in ("inspection", "alerts")) and
                          batch_rows is not None and all(type(row.get("is_abnormal")) is bool for row in batch_rows))
    missing_reasons = sum(not item["reason"].strip() for item in exceptions)
    handover_keys = [k for k in ("maintenance", "alert_events", "todos", "changes", "rights") if k in modules]
    monitoring_keys = [k for k in ("online", "batch", "inspection", "alerts") if k in modules]
    handover_items_total = sum(
        modules[k]["record_total"] for k in handover_keys if isinstance(modules[k].get("record_total"), int)
    ) if all(isinstance(modules[k].get("record_total"), int) for k in handover_keys) else None
    facts = {"people": people, "modules": modules,
             "page_summary": {
                 "monitoring_modules": monitoring_keys,
                 "handover_modules": handover_keys,
                 "handover_records_total": handover_items_total,
                 "module_labels_zh": {
                     "online": "交易流量监控", "batch": "批次监控", "inspection": "北极星巡检",
                     "alerts": "告警大屏监控", "maintenance": "维护通告", "alert_events": "生产事件",
                     "todos": "当前待办", "changes": "变更交接", "rights": "高权工单", "duty": "排班人员",
                 },
             },
             "checks": {"total": summary["total"], "checked": summary["checked"],
                        "unchecked": summary["total"] - summary["checked"], "annotated": summary["annotated"]},
             "exceptions": {"coverage_complete": exception_coverage,
                            "total": len(exceptions) if exception_coverage else None,
                            "missing_reason": missing_reasons if exception_coverage else None,
                            "observed_total": len(exceptions), "observed_missing_reason": missing_reasons},
             "batch": batch_facts, "online": online_facts, "rights": rights_facts,
             "evidence_total": len(candidates), "evidence_omitted": max(0, len(candidates) - MAX_EVIDENCE),
             "limitations": ["核对完成不代表故障解决；事项数量不能换算为人力利用率。",
                             "null 表示未知；只有成功返回的空列表才表示零项。",
                             "分布基于完整快照；最多展示60个分类，省略项单列计数；同名截断标签合并计数。"]}
    context = {"record_id": record["id"], "revision": record["revision"], "version": record["version"],
               "collected_at": snapshot.get("fetched_at"), "handover_date": record["handover_date"],
               "handover": record["handover"], "source": snapshot.get("source"), "truncated": projection.truncated}
    return {"context": context, "facts": facts, "evidence": evidence}
