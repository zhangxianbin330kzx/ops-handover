from copy import deepcopy
from datetime import date
import json
from types import SimpleNamespace

import pytest

from backend import site_adapters
from backend.app.assistant_queries import LatestQueries, MODULE_LABELS
from backend.app.config import PROJECT
from backend.app.errors import DomainError, IntegrationNoData, IntegrationNotConfigured
from backend.app.integrations.collection import GROUPS, SampleCollector, SiteCollector
from backend.app.integrations.duty import A_POST, SampleDutyProvider, SiteDutyProvider


DAY = date(2026, 11, 9)


def test_module_whitelist_is_explicit_and_closed():
    assert set(MODULE_LABELS) == {"inspection", "alerts", "changes", "todos", "duty", "batch", "online",
                                  "maintenance", "alert_events", "rights"}


def record(mode="production", handover="evening"):
    return {"id": "saved-record", "runtime_mode": mode, "handover_date": DAY.isoformat(), "handover": handover,
            "scenario": "sample", "revision": 7, "version": 10,
            "snapshot": {"raw": {"alerts": [{"alertKey": "OLD"}]}, "fetched_at": "old-time"},
            "checks": {"old-item": True}, "notes": {"old-item": "old note"},
            "exception_reasons": {"old-item": "old reason"}, "picks": {"incoming": "old person"},
            "manuals": [{"title": "old manual"}]}


def service(mode="production"):
    return SimpleNamespace(runtime_mode=mode,
                           collector=SampleCollector(PROJECT / "data") if mode == "demo" else SiteCollector(),
                           duty_provider=SampleDutyProvider(PROJECT / "data") if mode == "demo" else SiteDutyProvider())


def payload(module):
    values = {
        "inspection": [{"system": "SYS", "rule_name": "连接检查", "analyse_status": "异常", "check_result": "连接超时"}],
        "alerts": [{"alertKey": "ALERT-NEW", "sproject": "SYS", "status": "处理中", "summary": "连接中断"}],
        "changes": dict((key, [{"orderId": "CHANGE-NEW", "system": "SYS", "orderStatus": "待实施"}]
                         if key == "todoCountList" else []) for key, _ in GROUPS),
        "todos": [{"jira_key": "TODO-NEW", "jira_status": "待处理", "handover_content": "等待网络组核实"}],
        "duty": {"day_shift": [{"userName": "白班甲", "teamName": A_POST, "userAccount": "secret-account", "mobilePhone": "secret-phone"}],
                 "night_shift": [{"userName": "晚班乙", "teamName": A_POST}]},
        "batch": [{"system": "SYS", "region": "ROOM_A", "is_abnormal": True, "job_remains": 0,
                   "ignore_detail": "", "abnormal_detail": "批次执行后仍有异常"}],
        "online": {"SYS": {"system_name": "订单系统", "ROOM_A": None, "ROOM_B": 100, "autoSwitch": None}},
        "maintenance": [{"informTitle": "当天维护", "startTime": "2026-11-09 08:00:00", "endTime": "2026-11-09 20:00:00"}],
        "alert_events": [{"jiraKey": "INC-NEW", "sprojectKey": "SYS", "status": "处理中", "description": "连接异常"}],
        "rights": {"code": 0, "data": {"db_rightsApply_orders": ["RIGHT-NEW"], "sys_rightApply_orderCount": {"SYS": 2}}},
    }
    return values[module]


def adapters(monkeypatch, selected, value=None, exception=None):
    calls = []
    def tracked(module):
        def read(*args):
            calls.append((module, args))
            assert module == selected, "Unrequested adapter called"
            if exception:
                raise exception("secret credential and internal response")
            return deepcopy(value)
        return read
    for module in MODULE_LABELS:
        name = "get_duty" if module == "duty" else "collect_" + module
        monkeypatch.setattr(site_adapters, name, tracked(module))
    monkeypatch.setattr("backend.app.assistant_queries.domain.now", lambda: "2026-11-09T12:00:00+08:00")
    return calls


@pytest.mark.parametrize("module", list(MODULE_LABELS))
def test_production_queries_only_requested_module_without_old_state_or_mutation(monkeypatch, module):
    calls = adapters(monkeypatch, module, payload(module))
    saved = record()
    before = deepcopy(saved)
    result = LatestQueries(service(), saved).run(module)
    assert result["status"] == "ok"
    assert result["source"] == "upstream"
    assert result["scope"] == {"handover_date": DAY.isoformat(), "handover": "evening"}
    assert result["queried_at"] == "2026-11-09T12:00:00+08:00"
    assert [entry[0] for entry in calls] == [module]
    assert calls[0][1] == ((DAY,) if module == "duty" else (DAY, "evening"))
    assert all(item["module"] == module and item["id"] == "latest:{}:{}".format(module, index)
               for index, item in enumerate(result["evidence"], 1))
    assert all(not set(item).intersection({"checked", "note", "reason", "reason_required", "check_id"}) for item in result["evidence"])
    assert result["facts"]["evidence_total"] == len(result["evidence"])
    assert not any(text in json.dumps(result) for text in ("old-item", "old reason", "old note", "old person", "old manual", "secret-account", "secret-phone"))
    assert saved == before


@pytest.mark.parametrize("module", list(MODULE_LABELS))
def test_demo_queries_never_call_site_adapters(monkeypatch, module):
    calls = adapters(monkeypatch, "none")
    result = LatestQueries(service("demo"), record("demo")).run(module)
    assert result["status"] == "ok" and result["source"] == "sample"
    assert calls == []


@pytest.mark.parametrize("module", ["rights"])
def test_morning_rejects_evening_only_query_without_calling_source(monkeypatch, module):
    calls = adapters(monkeypatch, "none")
    result = LatestQueries(service(), record(handover="morning")).run(module)
    assert result["status"] == "unavailable_scope" and result["facts"] is None and result["evidence"] == []
    assert calls == []


@pytest.mark.parametrize("failure,status", [(IntegrationNotConfigured, "unconfigured"), (IntegrationNoData, "no_data"), (RuntimeError, "error")])
@pytest.mark.parametrize("module", ["alerts", "batch", "duty"])
def test_failures_are_safe_and_do_not_reuse_saved_data(monkeypatch, module, failure, status):
    adapters(monkeypatch, module, exception=failure)
    result = LatestQueries(service(), record()).run(module)
    assert result["status"] == status and result["facts"] is None and result["evidence"] == []
    assert "secret" not in json.dumps(result)


@pytest.mark.parametrize("module,value,status", [
    ("alerts", [], "ok"), ("alerts", None, "no_data"), ("alerts", {"wrong": []}, "error"),
    ("batch", [], "no_data"), ("online", {}, "no_data"), ("maintenance", [], "ok"),
    ("rights", {"code": 1, "data": {}}, "error"),
])
def test_source_contract_distinguishes_true_empty_unknown_and_invalid(monkeypatch, module, value, status):
    adapters(monkeypatch, module, value)
    result = LatestQueries(service(), record()).run(module)
    assert result["status"] == status
    if status == "ok":
        assert result["facts"]["record_total"] == 0
    else:
        assert result["facts"] is None and result["evidence"] == []


def test_nested_source_fields_are_never_stringified_into_metadata_or_statistics(monkeypatch):
    adapters(monkeypatch, "alerts", [{key: {"secret-nested": "must not leak"} for key in
                                     ("alertKey", "sproject", "level", "status", "summary", "createTime")}])
    result = LatestQueries(service(), record()).run("alerts")
    assert result["status"] == "ok"
    assert "secret-nested" not in json.dumps(result)
    assert result["evidence"][0]["content"] is None
    assert result["facts"]["system_counts"] == {"未提供": 1}


def test_counts_are_complete_while_evidence_and_text_are_bounded(monkeypatch):
    rows = [{"alertKey": "A{}".format(index), "status": "处理中", "summary": "长" * 900} for index in range(70)]
    adapters(monkeypatch, "alerts", rows)
    result = LatestQueries(service(), record()).run("alerts")
    assert result["facts"]["record_total"] == 70 and result["facts"]["status_counts"] == {"处理中": 70}
    assert result["facts"]["evidence_total"] == 70 and result["facts"]["evidence_omitted"] == 10
    assert len(result["evidence"]) == 60 and result["truncated"] is True
    assert len(result["evidence"][0]["content"]) == 480


@pytest.mark.parametrize("handover,expected", [
    ("morning", ["当日进行中", "时间不明待核实"]),
    ("evening", ["次日接班前", "当日进行中", "时间不明待核实"]),
])
def test_maintenance_filter_uses_bound_shift_window_and_query_time(monkeypatch, handover, expected):
    rows = [
        {"informTitle": "已结束", "startTime": "2026-11-09 08:00:00", "endTime": "2026-11-09 11:59:59"},
        {"informTitle": "次日接班前", "startTime": "2026-11-10 08:00:00", "endTime": "2026-11-10 18:00:00"},
        {"informTitle": "次日接班后", "startTime": "2026-11-10 09:00:00", "endTime": "2026-11-10 18:00:00"},
        {"informTitle": "当日进行中", "startTime": "2026-11-09 08:00:00", "endTime": "2026-11-09 18:00:00"},
        {"informTitle": "时间不明待核实", "startTime": "未知", "endTime": ""},
    ]
    calls = adapters(monkeypatch, "maintenance", rows)
    saved = record(handover=handover)
    before = deepcopy(saved)
    result = LatestQueries(service(), saved).run("maintenance")
    assert result["facts"]["record_total"] == len(expected)
    assert [item["title"] for item in result["evidence"]] == expected
    assert calls == [("maintenance", (DAY, handover))]
    assert saved == before


def test_duty_morning_uses_previous_night_and_current_day_without_contacts(monkeypatch):
    calls = adapters(monkeypatch, "duty", payload("duty"))
    result = LatestQueries(service(), record(handover="morning")).run("duty")
    assert [args[0] for _, args in calls] == [date(2026, 11, 8), DAY]
    assert result["facts"]["sides"]["outgoing"]["date"] == "2026-11-08"
    assert result["facts"]["sides"]["incoming"]["shift"] == "day_shift"
    assert "不代表此刻实际在岗" in result["facts"]["basis"]
    assert "secret" not in json.dumps(result)


def test_legacy_batch_summary_keeps_counts_unknown(monkeypatch):
    adapters(monkeypatch, "batch", {"summary": "批次仍在执行", "details": ["上游文件待到达"]})
    result = LatestQueries(service(), record()).run("batch")
    assert result["status"] == "ok"
    assert all(result["facts"][key] is None for key in ("record_total", "abnormal_count", "remaining_jobs"))
    assert "上游文件待到达" in result["evidence"][0]["content"]


def test_online_preserves_unknown_switch_and_room_share(monkeypatch):
    adapters(monkeypatch, "online", payload("online"))
    result = LatestQueries(service(), record()).run("online")
    assert result["evidence"][0]["auto_switch"] is None
    assert result["evidence"][0]["flows"][0]["percent"] is None
    assert result["facts"]["switch_counts"] == {"未知": 1}


@pytest.mark.parametrize("module", ["not-a-module", "../alerts", None, {}])
def test_unlisted_module_is_rejected_without_source_calls(monkeypatch, module):
    calls = adapters(monkeypatch, "none")
    with pytest.raises(DomainError) as failure:
        LatestQueries(service(), record()).run(module)
    assert failure.value.status == 422 and calls == []


def test_demo_cannot_use_a_production_collector_or_duty_provider(monkeypatch):
    calls = adapters(monkeypatch, "none")
    mismatched = service()
    mismatched.runtime_mode = "demo"
    for module in ("alerts", "duty"):
        result = LatestQueries(mismatched, record("demo")).run(module)
        assert result["status"] == "unconfigured"
    assert calls == []


def test_runtime_mismatch_is_rejected_before_query(monkeypatch):
    calls = adapters(monkeypatch, "none")
    with pytest.raises(DomainError) as failure:
        LatestQueries(service(), record("demo")).run("alerts")
    assert failure.value.code == "RUNTIME_MODE_MISMATCH" and calls == []
