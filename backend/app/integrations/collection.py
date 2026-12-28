"""核心采集编排：早晚双班覆盖变更、采集时间窗口标识、单模块重试与脱敏诊断日志。"""
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, time, timedelta
from time import monotonic

from .duty import CST, handover_duty
from backend import site_adapters
from .. import diagnostics
from ..errors import IntegrationNoData, IntegrationNotConfigured, IntegrationUnavailable

FILES = {
    "inspection": "sample_inspection.json", "alerts": "告警接口返回示例.json",
    "changes": "变更交接接口返回示例.json", "todos": "待办任务事项接口返回示例.json",
}
GROUPS = [("preAuditList", "预审 / 审批"), ("todoCountList", "待实施"),
          ("doingList", "实施中"), ("finishedList", "已完成"), ("elseList", "其他")]
LABELS = {"inspection": "北极星巡检情况", "alerts": "告警大屏监控", "changes": "变更交接", "todos": "待办事项", "duty": "值班人员"}


def keys_for(handover):
    """V5.2: 白班与晚班均纳入变更交接，完整追踪跨班变更步骤进度与未开始清单。"""
    return ["inspection", "alerts", "changes", "todos"]


def collection_time_window(key, day, handover):
    """Explicit collection window metadata shown on UI cards & detail modals (C3)."""
    prev_day = day - timedelta(days=1)
    next_day = day + timedelta(days=1)
    if key == "changes":
        if handover == "evening":
            return {
                "label": "晚间变更窗：{} 18:00 — {} 08:00".format(day.strftime("%m-%d"), next_day.strftime("%m-%d")),
                "start": datetime.combine(day, time(18), tzinfo=CST).isoformat(timespec="seconds"),
                "end": datetime.combine(next_day, time(8), tzinfo=CST).isoformat(timespec="seconds"),
            }
        return {
            "label": "跨夜收口与白班窗：{} 18:00 — {} 18:00".format(prev_day.strftime("%m-%d"), day.strftime("%m-%d")),
            "start": datetime.combine(prev_day, time(18), tzinfo=CST).isoformat(timespec="seconds"),
            "end": datetime.combine(day, time(18), tzinfo=CST).isoformat(timespec="seconds"),
        }
    if key == "todos":
        return {"label": "当前未关闭值班待办（跨班实时延续）", "start": None, "end": None}
    if key == "duty":
        if handover == "morning":
            return {"label": "{} 晚班 → {} 白班排班".format(prev_day.strftime("%m-%d"), day.strftime("%m-%d")), "start": None, "end": None}
        return {"label": "{} 白班 → {} 晚班排班".format(day.strftime("%m-%d"), day.strftime("%m-%d")), "start": None, "end": None}
    if handover == "morning":
        return {
            "label": "晚班窗口：{} 21:00 — {} 09:00".format(prev_day.strftime("%m-%d"), day.strftime("%m-%d")),
            "start": datetime.combine(prev_day, time(21), tzinfo=CST).isoformat(timespec="seconds"),
            "end": datetime.combine(day, time(9), tzinfo=CST).isoformat(timespec="seconds"),
        }
    return {
        "label": "白班窗口：{} 09:00 — {} 21:00".format(day.strftime("%m-%d"), day.strftime("%m-%d")),
        "start": datetime.combine(day, time(9), tzinfo=CST).isoformat(timespec="seconds"),
        "end": datetime.combine(day, time(21), tzinfo=CST).isoformat(timespec="seconds"),
    }


def valid_rows(value):
    return isinstance(value, list) and all(isinstance(row, dict) for row in value)


def valid_source(key, value):
    if key != "changes":
        return valid_rows(value)
    return value == [] or (isinstance(value, dict) and all(valid_rows(value.get(group)) for group, _ in GROUPS))


class SampleCollector:
    source = "sample"

    def __init__(self, data_dir):
        self.data_dir = data_dir

    def collect(self, key, day, handover, scenario):
        if scenario == "failed" or (scenario == "partial" and key == "alerts"):
            raise IntegrationUnavailable("模拟接口暂不可用")
        if scenario == "empty":
            return []
        source_dir = self.data_dir / "demo30" if scenario == "demo30" else self.data_dir
        try:
            value = json.loads((source_dir / FILES[key]).read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            raise IntegrationUnavailable("本地样例无法读取或 JSON 无效") from error
        if not valid_source(key, value):
            raise IntegrationUnavailable("返回的数据结构无效")
        return value


class SiteCollector:
    source = "upstream"

    def collect(self, key, day, handover, scenario):
        value = getattr(site_adapters, "collect_" + key)(day, handover)
        if value is None:
            raise IntegrationNoData("业务接口未返回查询结果")
        if not valid_source(key, value):
            raise IntegrationUnavailable("业务接口返回结构无效")
        return value


def build_collector(settings):
    return SampleCollector(settings.data_dir) if settings.runtime_mode == "demo" else SiteCollector()


def collect_single_source(collector, duty_provider, key, day, handover, scenario="sample"):
    """Collect one core source (or duty) with time_window metadata and sanitized diagnostics."""
    source = duty_provider.source if key == "duty" else collector.source
    window = collection_time_window(key, day, handover)
    started = monotonic()
    try:
        value = (handover_duty(duty_provider, handover, day, scenario) if key == "duty" else
                 collector.collect(key, day, handover, scenario))
        if value is None:
            raise IntegrationNoData("接口未返回查询结果")
        if key != "duty" and not valid_source(key, value):
            raise IntegrationUnavailable("返回的数据结构无效")
        message = "已采集（30 条联调模拟）" if scenario == "demo30" and key != "duty" else "已采集"
        diagnostics.emit("source_collect_ok", channel="collection", module=key, source=source,
                         status="ok", elapsed_ms=round((monotonic() - started) * 1000))
        return key, value, {
            "key": key, "label": LABELS[key], "status": "ok", "message": message,
            "source": source, "time_window": window,
        }
    except IntegrationNotConfigured:
        status, message, exc_type = "unconfigured", "接口或认证未接入，请联系管理员完成适配", "IntegrationNotConfigured"
    except IntegrationNoData:
        status, message, exc_type = "no_data", "接口未返回查询结果，请核实查询日期、条件和权限", "IntegrationNoData"
    except Exception as error:
        # 适配代码和第三方库的异常可能包含凭据或响应正文，不对外回显。
        status, message, exc_type = "error", "采集失败或返回结构无效，请检查接口适配和服务连接", type(error).__name__
    diagnostics.emit("source_collect_failed", channel="collection", module=key, source=source,
                     status=status, exception_type=exc_type, elapsed_ms=round((monotonic() - started) * 1000))
    return key, None, {
        "key": key, "label": LABELS[key], "status": status, "message": message,
        "source": source, "time_window": window,
    }


def collect_snapshot(collector, duty_provider, day, handover, scenario, runtime_mode="demo"):
    keys = keys_for(handover) + ["duty"]
    with ThreadPoolExecutor(max_workers=5) as executor:
        futures = {
            key: executor.submit(collect_single_source, collector, duty_provider, key, day, handover, scenario)
            for key in keys if key != "alerts"
        }
        # 同一轮内等排班查询结束，再让告警采集器取票（结合 SSO 单飞缓存避免并发互踢）。
        futures["duty"].result()
        futures["alerts"] = executor.submit(collect_single_source, collector, duty_provider, "alerts", day, handover, scenario)
        results = [futures[key].result() for key in keys]
    return {"raw": {key: value for key, value, request in results if key != "duty" and request["status"] == "ok"},
            "duty": next(value for key, value, _ in results if key == "duty"),
            "requests": [request for _, _, request in results],
            "fetched_at": datetime.now(CST).isoformat(timespec="seconds"), "source": collector.source,
            "runtime_mode": runtime_mode}
