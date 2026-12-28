"""Pure snapshot projection tests: no model, HTTP adapter, or database needed."""
from copy import deepcopy
from datetime import date
import json

import pytest

from backend.app import domain
from backend.app.assistant_context import MAX_EVIDENCE, MAX_TEXT, build_context
from backend.app.integrations.collection import keys_for
from backend.app.integrations.duty import A_POST, handover_side, member_key


def module(data, status="ok"):
    return {"status": status, "source": "upstream", "message": "测试接口", "data": data}


def record_with(raw=None, supplemental=None):
    handover = "evening"
    person = {"teamName": A_POST, "userName": "测试值班", "userAccount": "private-account",
              "mobilePhone": "13800009999", "token": "private-duty-token"}
    snapshot = {"raw": {key: [] for key in keys_for(handover)},
                "requests": [{"key": key, "status": "ok", "source": "upstream", "message": "已采集"}
                             for key in keys_for(handover) + ["duty"]],
                "source": "upstream", "fetched_at": "2026-11-09T08:05:00+08:00", "runtime_mode": "production",
                "duty": {role: handover_side([person], shift, date(2026, 11, 9))
                         for role, shift in (("outgoing", "day_shift"), ("incoming", "night_shift"))},
                "supplemental": {"batch": module([]), "online": module([]),
                                 "rights": module({"orders": [], "systems": {}})}}
    snapshot["raw"].update(raw or {})
    snapshot["supplemental"].update(supplemental or {})
    record = {"id": "record-one", "version": 4, "revision": 2, "handover_date": "2026-11-09",
              "handover": handover, "phase": "DRAFT", "manuals": [], "checks": {}, "notes": {},
              "exception_reasons": {}, "picks": {"outgoing": member_key(person)}, "snapshot": snapshot,
              "push_settings": {"token": "private-push-token", "group_id": "private-group"},
              "notice_edits": {"notice": "private-notice"}, "delivery_history": [{"receipt": "private-receipt"}]}
    refresh_items(record)
    return record


def refresh_items(record):
    items = domain.snapshot_items(record["snapshot"], record["handover"])
    for index, item in enumerate(items):
        if not item["id"].endswith(("-empty", "-review")) and item["key"] != "rights":
            item["id"] = "{}-{}".format(item["key"], index)
    record["snapshot"]["items"] = items


@pytest.mark.parametrize("status", ["unconfigured", "no_data", "error"])
def test_unavailable_values_remain_unknown_and_successful_empty_lists_are_zero(status):
    record = record_with(supplemental={key: module(None, status) for key in ("batch", "online", "rights")})
    record["snapshot"]["requests"][0]["status"] = status
    record["snapshot"]["raw"].pop("inspection")
    refresh_items(record)
    unknown = build_context(record)["facts"]
    for key in ("inspection", "batch", "online", "rights"):
        assert unknown["modules"][key]["record_total"] is None
        assert unknown["modules"][key]["status_counts"] is None
        assert unknown["modules"][key]["system_counts"] is None
    assert unknown["batch"]["abnormal_count"] is None
    assert unknown["batch"]["remaining_jobs"] is None
    assert unknown["rights"]["order_total"] is None
    assert unknown["rights"]["system_counts"] is None
    assert unknown["exceptions"] == {"coverage_complete": False, "total": None, "missing_reason": None,
                                     "observed_total": 0, "observed_missing_reason": 0}
    empty = build_context(record_with())["facts"]
    for key in ("inspection", "alerts", "changes", "todos", "batch", "online", "rights"):
        assert empty["modules"][key]["record_total"] == 0
    assert empty["modules"]["inspection"]["status_counts"] == {}
    assert empty["batch"]["abnormal_count"] == empty["batch"]["remaining_jobs"] == 0
    assert empty["rights"]["order_total"] == 0 and empty["rights"]["system_counts"] == {}


def test_full_counts_separate_business_records_checks_and_independent_rights_statistics():
    record = record_with(raw={
        "inspection": [{"system": "ORDER", "rule_name": "内存", "analyse_status": "待处理", "check_result": "内存偏高"}],
        "alerts": [{"alertKey": "A-1", "sproject": "ORDER", "status": "处理中", "summary": "连接中断"},
                   {"alertKey": "A-2", "sproject": "USER", "status": "已关闭", "summary": "已恢复"}],
        "todos": [{"jira_key": "TODO-1", "status": "进行中", "handover_content": "明早复查连接数"}],
    }, supplemental={
        "batch": module([{"system": "ORDER", "region": "A", "is_abnormal": True, "job_remains": 3, "ignore_detail": ""},
                         {"system": "ORDER", "region": "B", "is_abnormal": False, "job_remains": 0, "ignore_detail": "维护期"}]),
        "online": module([{"code": "ORDER", "name": "订单", "autoSwitch": False, "flows": [{"room": "机房A", "percent": None}]}]),
        "rights": module({"orders": [{"id": "rights-1", "number": "DB-1"}], "systems": {"SYS1": 7, "SYS2": 0}}),
    })
    record["checks"] = {item["id"]: True for item in record["snapshot"]["items"]}
    first = domain.exception_items(record)[0]
    record["exception_reasons"][first["id"]] = "根因待查，已提取日志交网络组分析"
    result = build_context(record)
    facts = result["facts"]
    assert facts["modules"]["alerts"]["record_total"] == 2
    assert facts["modules"]["alerts"]["status_counts"] == {"处理中": 1, "已关闭": 1}
    assert facts["modules"]["alerts"]["system_counts"] == {"ORDER": 1, "USER": 1}
    assert facts["modules"]["batch"]["record_total"] == 2
    assert facts["modules"]["batch"]["review_total"] == 1
    assert facts["batch"]["abnormal_count"] == 1 and facts["batch"]["remaining_jobs"] == 3
    assert facts["checks"]["unchecked"] == 0
    assert facts["exceptions"] == {"coverage_complete": True, "total": 3, "missing_reason": 2,
                                    "observed_total": 3, "observed_missing_reason": 2}
    assert facts["rights"]["order_total"] == 1 and facts["rights"]["system_counts"] == {"SYS1": 7, "SYS2": 0}
    assert facts["online"]["switch_counts"] == {"停用": 1}
    assert any(item.get("reason") == record["exception_reasons"][first["id"]] for item in result["evidence"])
    assert any(item.get("content") == "明早复查连接数" for item in result["evidence"])
    assert next(item for item in result["evidence"] if item["module"] == "online")["flows"][0]["percent"] is None
    assert result["context"] == {"record_id": "record-one", "revision": 2, "version": 4,
                                 "collected_at": "2026-11-09T08:05:00+08:00", "handover_date": "2026-11-09",
                                 "handover": "evening", "source": "upstream", "truncated": False}


def test_people_and_evidence_are_whitelisted_and_projection_does_not_mutate_the_record():
    record = record_with(raw={"todos": [{"jira_key": "TODO-1", "handover_content": "保留待办正文",
                                        "assignee": "private-assignee", "handover_by": "private-handover-account",
                                        "token": "private-raw-token", "phone": "private-raw-phone"}]})
    before = deepcopy(record)
    result = build_context(record)
    assert record == before
    assert result == build_context(record)
    outgoing = result["facts"]["people"]["outgoing"]
    assert set(outgoing) == {"name", "source", "date", "shift", "kind"}
    assert outgoing["name"] == "测试值班" and outgoing["shift"] == "day_shift" and outgoing["date"] == "2026-11-09"
    serialized = json.dumps(result, ensure_ascii=False)
    for forbidden in ("private-", "13800009999", "userAccount", "mobilePhone", "push_settings", "delivery_history", "notice_edits"):
        assert forbidden not in serialized
    assert all(set(("id", "module", "title")).issubset(item) and "raw" not in item for item in result["evidence"])


def test_summary_only_batch_does_not_invent_counts_and_missing_duty_stays_unknown():
    record = record_with(supplemental={"batch": module({"summary": "一个批次运行中", "details": ["系统A仍在处理"]})})
    record["snapshot"]["duty"] = None
    result = build_context(record)
    assert result["facts"]["batch"]["remaining_jobs"] is None
    assert result["facts"]["batch"]["abnormal_count"] is None
    assert result["facts"]["modules"]["batch"]["record_total"] is None
    assert result["facts"]["people"]["incoming"]["date"] is None
    assert result["facts"]["people"]["incoming"]["kind"] == "error"
    assert "系统A仍在处理" in next(item for item in result["evidence"] if item["module"] == "batch")["content"]


def test_evidence_cap_prioritizes_required_reasons_then_unchecked_without_reducing_facts():
    record = record_with(raw={"alerts": [{"alertKey": "A-{}".format(i), "status": "已关闭", "sproject": "SYS"} for i in range(70)]})
    record["checks"] = {item["id"]: True for item in record["snapshot"]["items"]}
    record["snapshot"]["raw"]["alerts"][-1]["status"] = "处理中"
    unchecked_id = [item["id"] for item in record["snapshot"]["items"] if item["key"] == "alerts"][-2]
    record["checks"][unchecked_id] = False
    result = build_context(record)
    assert len(result["evidence"]) == MAX_EVIDENCE
    assert result["context"]["truncated"] is True
    assert result["evidence"][0]["reason_required"] is True
    assert result["evidence"][1]["id"] == unchecked_id
    assert result["facts"]["modules"]["alerts"]["record_total"] == 70
    assert result["facts"]["modules"]["alerts"]["status_counts"] == {"已关闭": 69, "处理中": 1}
    assert result["facts"]["evidence_omitted"] == result["facts"]["evidence_total"] - MAX_EVIDENCE


def test_long_text_is_unicode_safe_and_counts_with_many_categories_keep_omitted_totals():
    record = record_with(raw={"inspection": [{"system": "SYS-{}".format(i), "rule_name": "磁盘", "check_result": "😀" * (MAX_TEXT + 1)} for i in range(65)]})
    result = build_context(record)
    module_facts = result["facts"]["modules"]["inspection"]
    assert module_facts["record_total"] == 65
    assert len(module_facts["system_counts"]) == 60
    assert module_facts["system_counts_omitted_categories"] == 5
    assert sum(module_facts["system_counts"].values()) + module_facts["system_counts_omitted_records"] == 65
    assert len(result["evidence"][0]["content"]) == MAX_TEXT
    assert result["evidence"][0]["content"].endswith("…")
    assert result["context"]["truncated"] is True


def test_text_truncation_is_marked_even_when_the_evidence_list_fits():
    record = record_with(raw={"todos": [{"jira_key": "TODO-1", "handover_content": "文" * (MAX_TEXT + 1)}]})
    result = build_context(record)
    assert len(result["evidence"]) < MAX_EVIDENCE
    assert result["facts"]["evidence_omitted"] == 0
    assert result["context"]["truncated"] is True
    assert len(next(item for item in result["evidence"] if item["module"] == "todos")["content"]) == MAX_TEXT


@pytest.mark.parametrize("value", [{"account": "private-nested-account", "token": "private-nested-token"},
                                    [{"phone": "private-nested-phone"}]])
def test_complex_business_text_is_not_serialized_into_evidence(value):
    record = record_with(raw={"todos": [{"jira_key": "TODO-1", "handover_content": value}]})
    result = build_context(record)
    assert next(item for item in result["evidence"] if item["module"] == "todos")["content"] is None
    assert "private-" not in json.dumps(result, ensure_ascii=False)


def test_complex_business_labels_cannot_leak_through_domain_display_strings():
    secret = {"token": "private-embedded-token"}
    record = record_with(raw={"alerts": [{"alertKey": secret, "sproject": secret, "status": secret,
                                          "createTime": secret, "summary": "普通告警正文"}]})
    result = build_context(record)
    alert = next(item for item in result["evidence"] if item["module"] == "alerts")
    assert alert["title"] == "事项字段格式待核实"
    assert alert["status"] == alert["system"] == "未提供"
    assert result["facts"]["modules"]["alerts"]["record_total"] == 1
    assert "private-" not in json.dumps(result, ensure_ascii=False)
