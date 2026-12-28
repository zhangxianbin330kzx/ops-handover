"""Query one existing read-only source without updating the saved handover."""
from collections import Counter
from datetime import date, datetime
from time import monotonic

from backend import site_adapters
from . import domain
from . import diagnostics
from .assistant_context import MAX_CATEGORIES, MAX_EVIDENCE, Projection
from .errors import DomainError, IntegrationNoData, IntegrationNotConfigured, IntegrationUnavailable
from .integrations.collection import GROUPS, LABELS as CORE_LABELS, valid_source
from .integrations.duty import handover_duty
from .integrations.handover_info import INFO_LABELS, filter_maintenance, validate_info
from .integrations.rights import validate_rights
from .integrations.supplemental import LABELS as EXTRA_LABELS, demo_supplemental, validate_batch, validate_online


MODULE_LABELS = {key: CORE_LABELS[key] for key in ("inspection", "alerts", "changes", "todos", "duty")}
MODULE_LABELS.update({key: EXTRA_LABELS[key] for key in ("batch", "online", "maintenance", "alert_events", "rights")})
ADAPTER_NAMES = {"batch": "collect_batch", "online": "collect_online", "maintenance": "collect_maintenance",
                 "alert_events": "collect_alert_events", "rights": "collect_rights"}
MESSAGES = {
    "unconfigured": "接口或认证未接入，请联系管理员完成适配",
    "no_data": "接口未返回可用结果，请核实查询日期、条件和权限",
    "error": "查询失败或返回结构无效，请检查接口适配和服务连接",
    "unavailable_scope": "本模块仅在晚班交接口径中查询，本次早班交接未查询",
}


class LatestQueries:
    def __init__(self, service, record):
        self.service = service
        self.record = record

    def run(self, module):
        if not isinstance(module, str) or module not in MODULE_LABELS:
            raise DomainError("不支持的只读查询模块", 422, "INVALID_ASSISTANT_MODULE")
        mode = self.service.runtime_mode
        if mode not in ("demo", "production") or self.record.get("runtime_mode") != mode:
            raise DomainError("交接记录与当前运行模式不一致", 409, "RUNTIME_MODE_MISMATCH")
        scope = {"handover_date": self.record["handover_date"], "handover": self.record["handover"]}
        source = "sample" if mode == "demo" else "upstream"
        result = {"module": module, "label": MODULE_LABELS[module], "status": "ok", "source": source,
                  "queried_at": domain.now(), "scope": scope, "truncated": False, "facts": None, "evidence": []}
        started = monotonic()
        diagnostics.emit("business_query_start", module=module)
        if module == "rights" and scope["handover"] != "evening":
            diagnostics.emit("business_query_end", module=module, status="unavailable_scope", elapsed_ms=0)
            return dict(result, status="unavailable_scope", message=MESSAGES["unavailable_scope"])
        try:
            day = date.fromisoformat(scope["handover_date"])
            data = self._collect(module, day, scope["handover"], source)
            result["queried_at"] = domain.now()
            if module == "maintenance":
                data = filter_maintenance({"status": "ok", "data": data}, day,
                                          scope["handover"], datetime.fromisoformat(result["queried_at"]))["data"]
            facts, evidence, truncated = project(module, data)
            result.update(facts=facts, evidence=evidence, truncated=truncated)
            diagnostics.emit("business_query_end", module=module, status="ok",
                             elapsed_ms=round((monotonic() - started) * 1000))
            return result
        except IntegrationNotConfigured:
            status = "unconfigured"
        except IntegrationNoData:
            status = "no_data"
        except Exception as error:
            # Never expose adapter exceptions: they can contain credentials or response bodies.
            status = "error"
            diagnostics.emit("business_query_exception", module=module, exception_type=type(error).__name__)
        diagnostics.emit("business_query_end", module=module, status=status,
                         elapsed_ms=round((monotonic() - started) * 1000))
        return dict(result, status=status, message=MESSAGES[status], queried_at=domain.now())

    def _collect(self, module, day, handover, source):
        if module == "duty":
            provider = self.service.duty_provider
            if provider.source != source:
                raise IntegrationNotConfigured("Duty source does not match runtime")
            return handover_duty(provider, handover, day, self.record["scenario"])
        if module in CORE_LABELS:
            collector = self.service.collector
            if collector.source != source:
                raise IntegrationNotConfigured("Business source does not match runtime")
            data = collector.collect(module, day, handover, self.record["scenario"])
            if data is None:
                raise IntegrationNoData("No query result")
            if not valid_source(module, data):
                raise IntegrationUnavailable("Invalid source rows")
            return data
        if source == "sample":
            # This helper only constructs local fixtures. No site adapters are invoked.
            return demo_supplemental(handover)[module]["data"]
        adapter = getattr(site_adapters, ADAPTER_NAMES[module], None)
        if not callable(adapter):
            raise IntegrationNotConfigured("No source adapter")
        value = adapter(day, handover)
        if module in INFO_LABELS:
            return validate_info(module, value)
        return {"batch": validate_batch, "online": validate_online, "rights": validate_rights}[module](value)


def project(module, data):
    """Whitelist only this query's facts; saved checks, picks and reasons are not consulted."""
    projection = Projection()
    evidence, total = [], 0

    def add(values):
        nonlocal total
        total += 1
        if len(evidence) < MAX_EVIDENCE:
            evidence.append(projection.evidence(dict(values, id="latest:{}:{}".format(module, total), module=module)))
        else:
            projection.truncated = True

    def label(value):
        return projection.text(value) or "未提供"

    def title(*values):
        return " · ".join(label(value) for value in values)

    def distribution(facts, name, rows, field):
        def category(row):
            value = row.get(field)
            return str(value).strip() if isinstance(value, (str, int, float, bool)) and str(value).strip() else "未提供"
        projection.distribution(facts, name, Counter(category(row) for row in rows))

    if module == "duty":
        facts = {"sides": {}, "basis": "按本次交接日期和方向查询的排班，未沿用已保存的人员选择，也不代表此刻实际在岗。"}
        for role in ("outgoing", "incoming"):
            side = data[role]
            facts["sides"][role] = {"date": projection.text(side["duty_date"]), "shift": side["shift"],
                                    "member_total": len(side["members"])}
            for person in side["members"]:
                add({"title": title(person.get("userName"), person.get("teamName")), "role": role,
                     "name": projection.text(person.get("userName")), "post": projection.text(person.get("teamName")),
                     "date": side["duty_date"], "shift": side["shift"]})
    elif module == "rights":
        facts = {"order_total": len(data["orders"]), "system_total": len(data["systems"]),
                 "system_count_basis": "分系统权限申请数量，与高权工单清单分别统计"}
        projection.distribution(facts, "system_counts", data["systems"])
        for row in data["orders"]:
            add({"title": row["number"]})
    elif module == "batch":
        rows = data if isinstance(data, list) else None
        facts = {"record_total": len(rows) if rows is not None else None,
                 "abnormal_count": sum(row["is_abnormal"] for row in rows) if rows is not None else None,
                 "remaining_jobs": sum(row["job_remains"] for row in rows) if rows is not None else None}
        if rows is None:
            add({"title": MODULE_LABELS[module], "content": "\n".join([data["summary"]] + data.get("details", []))})
        else:
            for row in rows:
                add({"title": title(row["system"], row["region"]), "system": row["system"], "region": row["region"],
                     "is_abnormal": row["is_abnormal"], "remaining_jobs": row["job_remains"],
                     "abnormal_detail": row.get("abnormal_detail"), "ignore_detail": row["ignore_detail"]})
    elif module == "online":
        facts = {"record_total": len(data)}
        projection.distribution(facts, "switch_counts", Counter(
            "启用" if row.get("autoSwitch") is True else "停用" if row.get("autoSwitch") is False else "未知" for row in data))
        for row in data:
            flows = row.get("flows")
            if flows is None:
                flows = [{"room": room, "percent": row.get(room)} for room in ("east", "west")]
            if len(flows) > MAX_CATEGORIES:
                projection.truncated = True
            add({"title": row["name"], "system": row["code"], "auto_switch": row.get("autoSwitch"),
                 "flows": [{"room": projection.text(flow["room"]), "percent": flow["percent"]} for flow in flows[:MAX_CATEGORIES]],
                 "flows_omitted": max(0, len(flows) - MAX_CATEGORIES)})
    elif module in INFO_LABELS:
        facts = {"record_total": len(data)}
        distribution(facts, "status_counts", data, "status")
        if module == "alert_events":
            distribution(facts, "system_counts", data, "sprojectKey")
        fields = ("informContent", "areaContent") if module == "maintenance" else ("eventContent", "eventRectification", "description", "summary")
        for row in data:
            add({"title": row.get("informTitle") or row.get("jiraKey") or row.get("eventContent") or MODULE_LABELS[module],
                 "status": row.get("status"), "system": row.get("sprojectKey"),
                 "time": row.get("startTime") or row.get("createTime"), "end_time": row.get("endTime"),
                 "content": "\n".join(row[field] for field in fields if row.get(field))})
    else:
        rows = ([dict(row, stage=stage) for group, stage in GROUPS for row in data[group]]
                if module == "changes" and data != [] else data)
        facts = {"record_total": len(rows)}
        status_field = {"inspection": "analyse_status", "alerts": "status", "changes": "orderStatus", "todos": "jira_status"}[module]
        statuses = [dict(row, status_value=(row.get(status_field) or row.get("status")) if module == "todos"
                         else row.get(status_field)) for row in rows]
        distribution(facts, "status_counts", statuses, "status_value")
        if module != "todos":
            distribution(facts, "system_counts", rows, "sproject" if module == "alerts" else "system")
        if module == "changes":
            distribution(facts, "stage_counts", rows, "stage")
        for row in rows:
            if module == "inspection":
                values = {"title": title(row.get("system"), row.get("rule_name")), "system": projection.text(row.get("system")),
                          "status": projection.text(row.get("analyse_status")), "time": projection.text(row.get("check_time")),
                          "content": projection.text(row.get("check_result"))}
            elif module == "alerts":
                values = {"title": title(row.get("alertKey"), row.get("sproject"), row.get("level"), row.get("status")),
                          "system": projection.text(row.get("sproject")), "status": projection.text(row.get("status")),
                          "level": projection.text(row.get("level")), "time": projection.text(row.get("createTime")),
                          "content": projection.text(row.get("summary"))}
            elif module == "changes":
                values = {"title": title(row.get("orderId"), row.get("system"), row.get("orderStatus")),
                          "system": projection.text(row.get("system")), "status": projection.text(row.get("orderStatus")),
                          "stage": row["stage"], "time": projection.text(row.get("beginTime") or row.get("endTime"))}
            else:
                values = {"title": title(row.get("jira_key")), "status": projection.text(row.get("jira_status") or row.get("status")),
                          "time": projection.text(row.get("handover_time")), "content": projection.text(row.get("handover_content"))}
            add(values)
    facts.update(evidence_total=total, evidence_omitted=max(0, total - MAX_EVIDENCE))
    return facts, evidence, projection.truncated
