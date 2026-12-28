import json
from datetime import date

import pytest

from backend.app import domain
from backend.app.integrations.collection import SampleCollector
from backend.app.integrations.duty import A_POST, DISPATCH_POST, handover_side, member_key
from backend.app.integrations.supplemental import unavailable
from backend.tests.test_handover_api import historical_rejection, PNG, action, client, create, explain, get, manual, settings, start, submit


@pytest.fixture
def anomalies(monkeypatch):
    rows = {
        "inspection": [{"system": "SYS", "rule_name": "规则1"}, {"system": "SYS", "rule_name": "规则2"}],
        "alerts": [
            {"alertKey": "CLOSED", "status": "已关闭"}, {"alertKey": "OPEN", "status": "处理中"},
            {"alertKey": "DONE", "status": "已完成"},
            {"alertKey": "UNKNOWN", "status": None},
        ],
    }
    monkeypatch.setattr(SampleCollector, "collect", lambda self, key, *args: rows.get(key, []))
    batch = [
        {"system": "SYS", "region": "A", "is_abnormal": True, "job_remains": 0, "ignore_detail": ""},
        {"system": "SYS", "region": "B", "is_abnormal": False, "job_remains": 7, "ignore_detail": ""},
    ]
    monkeypatch.setattr("backend.app.service.collect_supplemental", lambda *args: {
        "batch": {"status": "ok", "source": "sample", "data": batch},
        "online": {"status": "ok", "source": "sample", "data": [
            {"code": "SYS", "name": "系统", "flows": [], "autoSwitch": False}]},
    })


def test_required_reasons_are_projected_and_guard_submit_and_direct_deliveries(client, anomalies):
    record = create(client, scenario="sample")
    items = record["exception_items"]
    assert [item["group"] for item in items] == ["inspection", "inspection", "alerts", "alerts", "batch"]
    assert len({item["id"] for item in items}) == 5
    assert all(not item["reason"] for item in items)
    assert any("OPEN" in item["title"] for item in items) and any("UNKNOWN" in item["title"] for item in items)
    assert not any("CLOSED" in item["title"] or "DONE" in item["title"] for item in items)
    assert items[-1]["title"] == "SYS · A"
    assert client.get("/api/handovers/" + record["id"] + "/summary").json()["exception_items"] == items
    for path, fields in (("/submit", {}), ("/deliveries/brief", {"image": PNG}), ("/deliveries/notice", {})):
        error = action(client, record, path, fields, status=422)
        assert error["error"]["code"] == "EXCEPTION_REASONS_REQUIRED"
    saved = get(client, record)
    assert saved["phase"] == "DRAFT" and saved["version"] == record["version"] and not saved["delivery_history"]


def test_batch_reasons_expose_unambiguous_system_and_region_and_keep_saved_ids(client, monkeypatch):
    pairs = [("SYS · A", "B"), ("SYS", "A · B")]
    monkeypatch.setattr("backend.app.service.collect_supplemental", lambda *args: {
        "batch": {"status": "ok", "source": "sample", "data": [
            {"system": system, "region": region, "is_abnormal": True, "job_remains": 0, "ignore_detail": ""}
            for system, region in pairs]},
        "online": unavailable("online"),
    })
    record = create(client)
    items = [item for item in record["exception_items"] if item["group"] == "batch"]
    assert items[0]["title"] == items[1]["title"]
    assert len({item["id"] for item in items}) == 2
    assert [(item["system"], item["region"]) for item in items] == pairs
    reasons = {item["id"]: "测试说明{}".format(index) for index, item in enumerate(items)}
    saved = action(client, record, "", {"exception_reasons": reasons}, method="PATCH")
    saved_items = [item for item in saved["exception_items"] if item["group"] == "batch"]
    assert saved["exception_reasons"] == reasons
    assert [(item["id"], item["system"], item["region"], item["reason"]) for item in saved_items] == [
        (item["id"], system, region, reasons[item["id"]]) for item, (system, region) in zip(items, pairs)]
    assert client.get("/api/handovers/" + record["id"] + "/summary").json()["exception_items"] == saved["exception_items"]


@pytest.mark.parametrize("status,required", [
    ("已关闭", False), (" 已关闭 ", False), ("已完成", False), (" 已完成 ", False),
    ("处理中", True), (None, True), ("", True),
])
def test_alert_reason_requirement_follows_explicit_status(client, monkeypatch, status, required):
    monkeypatch.setattr(SampleCollector, "collect", lambda self, key, *args:
                        [{"alertKey": "TEST-ALERT", "status": status}] if key == "alerts" else [])
    monkeypatch.setattr("backend.app.service.collect_supplemental", lambda *args:
                        {key: unavailable(key) for key in ("batch", "online")})
    record = create(client)
    alert_items = [item for item in record["items"] if item["key"] == "alerts"]
    assert len(alert_items) == 1
    assert record["checks"].get(alert_items[0]["id"]) is not True
    assert [item["id"] for item in record["exception_items"]] == ([alert_items[0]["id"]] if required else [])
    summary = client.get("/api/handovers/" + record["id"] + "/summary").json()
    assert summary["exception_items"] == record["exception_items"]
    result = action(client, record, "/submit", status=422 if required else 200)
    if required:
        assert result["error"]["code"] == "EXCEPTION_REASONS_REQUIRED"
    else:
        assert result["phase"] == "READY"
        assert result["exception_reasons"] == {}


def test_reason_edits_merge_preserve_other_draft_fields_and_reset_only_after_recollection(client, anomalies):
    record = create(client, scenario="sample")
    person = record["snapshot"]["duty"]["outgoing"]["members"][0]
    first, second = [item["id"] for item in record["exception_items"][:2]]
    record = action(client, record, "", {"manuals": [manual()], "advice_state": "ignore",
                    "picks": {"outgoing": member_key(person)}, "exception_reasons": {first: "测试说明甲"}}, method="PATCH")
    updated = action(client, record, "", {"exception_reasons": {second: "  测试说明乙  "}}, method="PATCH")
    assert updated["exception_reasons"] == {first: "测试说明甲", second: "测试说明乙"}
    assert updated["manuals"] == record["manuals"] and updated["picks"] == record["picks"]
    assert updated["advice_state"] == "ignore"
    section = updated["notice"].split("【北极星巡检情况】", 1)[1].split("【告警大屏监控】", 1)[0]
    assert "1. SYS · 规则1" in section and "2. SYS · 规则2" in section
    assert "巡检结果：" not in section
    assert section.index("规则1") < section.index("异常原因：测试说明甲") < section.index("规则2") < section.index("异常原因：测试说明乙")
    assert updated["notice"].count("测试说明甲") == 1
    assert "【告警与批次异常原因】已填 0 / 3 项" in updated["notice"]
    assert "批次 · SYS · A：未填写" in updated["notice"]
    assert action(client, record, "", {"exception_reasons": {second: ""}}, method="PATCH", status=409)["error"]["code"] == "STALE_VERSION"
    for reasons in ({"invalid": "错误"}, {first: "长" * 2001}, {first: 1}, {first: None}):
        action(client, updated, "", {"exception_reasons": reasons}, method="PATCH", status=422)
    cleared = action(client, updated, "", {"exception_reasons": {first: "  "}}, method="PATCH")
    assert cleared["exception_reasons"] == {second: "测试说明乙"}
    old_version = client.get("/api/handovers/{}/versions/{}".format(record["id"], updated["revision"])).json()
    assert old_version["exception_items"] == updated["exception_items"]
    pending = submit(client, cleared)
    rejected = historical_rejection(client, pending, "重新核实")
    assert rejected["round_history"][0]["exception_items"] == pending["exception_items"]
    new = action(client, rejected, "/recollect")
    # V5.2 carries over matching exception reasons across recollection and flags them in inherited_reason_ids for review.
    assert len(new["exception_reasons"]) == len(rejected["exception_reasons"])
    assert set(new["inherited_reason_ids"]) == set(new["exception_reasons"])
    assert {item["id"] for item in new["exception_items"]}.isdisjoint(item["id"] for item in pending["exception_items"])
    assert action(client, new, "", {"exception_reasons": {first: "过期"}}, method="PATCH", status=422)["error"]["code"] == "INVALID_EXCEPTION_ITEM"


def test_image_and_text_must_start_after_submit_and_repeat_once_per_new_round(client, anomalies):
    record = explain(client, create(client, scenario="sample"))
    for kind, fields in (("brief", {"image": PNG}), ("notice", {})):
        assert action(client, record, "/deliveries/" + kind, fields, status=409)["error"]["code"] == "MESSAGE_NOT_READY"
    image_tasks, notice_tasks = set(), set()
    for number in (1, 2):
        ready = action(client, record, "/submit")
        assert ready["deliveries"] == {"brief": None, "notice": None}
        assert action(client, ready, "/deliveries/notice", status=409)["error"]["code"] == "IMAGE_REQUIRED"
        image = action(client, ready, "/deliveries/brief", {"image": PNG})
        assert action(client, image, "/deliveries/brief")["deliveries"]["brief"] == image["deliveries"]["brief"]
        pending = action(client, image, "/deliveries/notice")
        image_tasks.add(pending["deliveries"]["brief"]["task_id"])
        notice_tasks.add(pending["deliveries"]["notice"]["task_id"])
        assert pending["deliveries"]["brief"]["group_id"] == pending["deliveries"]["notice"]["group_id"]
        assert pending["phase"] == "PENDING_CONFIRM" and pending["round"] == number
        record = historical_rejection(client, pending, "重新核对")
    assert len(image_tasks) == len(notice_tasks) == 2
    assert record["revision"] == ready["revision"]
    assert client.get("/api/handovers/{}/image?revision={}".format(record["id"], record["revision"])).status_code == 200


def test_legacy_failed_task_retries_same_body_and_target_without_retroactive_gate(client, anomalies):
    ready = start(client, create(client, scenario="sample"))
    action(client, ready, "/deliveries/brief", {"image": PNG, "failure_mode": "brief-failed"}, status=502)
    service = client.app.extensions["handover_service"]
    with service.store.connection(write=True) as connection:
        historical = service.store.get(connection, ready["id"])
        historical.pop("paired_round")
        historical.pop("exception_reasons")
        old_task = domain.task_id(historical, "brief")
        connection.execute("UPDATE deliveries SET task_id=? WHERE handover_id=?", (old_task, ready["id"]))
        connection.execute("UPDATE handovers SET body=? WHERE id=?", (json.dumps(historical), ready["id"]))
    failed = get(client, ready)
    assert failed["deliveries"]["brief"]["task_id"] == old_task
    assert all(not item["reason"] for item in failed["exception_items"])
    retried = action(client, failed, "/deliveries/brief")
    assert retried["deliveries"]["brief"]["status"] == "success"
    assert retried["deliveries"]["brief"]["attempts"] == 2
    assert retried["deliveries"]["brief"]["group_id"] == failed["deliveries"]["brief"]["group_id"]
    assert retried["exception_gate_active"] is False
    pending = action(client, retried, "/deliveries/notice")
    assert pending["phase"] == "PENDING_CONFIRM"
    assert pending["deliveries"]["notice"]["group_id"] == retried["deliveries"]["brief"]["group_id"]
    back = historical_rejection(client, pending, "开始新一轮")
    assert back["exception_gate_active"] is True
    assert action(client, back, "/submit", status=422)["error"]["code"] == "EXCEPTION_REASONS_REQUIRED"


def test_default_dispatch_order_does_not_replace_explicit_or_historical_a_post():
    a = {"teamName": A_POST, "userName": "A岗"}
    d1 = {"teamName": DISPATCH_POST, "userName": "调度甲"}
    d2 = {"teamName": DISPATCH_POST, "userName": "调度乙"}
    def side(members):
        return handover_side(members, "day_shift", date(2026, 11, 2))
    assert side([a])["person"] == a
    assert side([a, d1])["person"] == d1
    ambiguous = side([a, d1, d2])
    assert ambiguous["person"] is None and "调度有 2 人" in ambiguous["note"]
    chosen = {"snapshot": {"duty": {"outgoing": side([a, d1])}}, "picks": {"outgoing": member_key(a)}}
    assert domain.role_person(chosen, "outgoing")["name"] == a["userName"]
    historical = {"snapshot": {"duty": {"outgoing": dict(side([a, d1]), person=a)}}, "picks": {}}
    assert domain.role_person(historical, "outgoing")["name"] == a["userName"]
