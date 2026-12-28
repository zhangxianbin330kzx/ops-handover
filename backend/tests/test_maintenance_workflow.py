from copy import deepcopy
from datetime import datetime
import hashlib
import json
from unittest.mock import Mock

import pytest

from backend.app import domain
from backend.app.integrations.duty import CST, member_key
from backend.app.integrations.handover_info import validate_info
from backend.app.integrations.supplemental import demo_supplemental
from backend.tests.test_handover_api import PNG, action, check_remaining, client, create, explain, get, manual, settings, submit
from backend.tests.test_notice_editing import edit


DAY = "2026-11-09"


@pytest.fixture
def maintenance(monkeypatch):
    state = {"at": datetime(2026, 11, 9, 17, 0, tzinfo=CST), "module": {
        "status": "ok", "source": "sample", "message": "演示维护",
        "data": validate_info("maintenance", [{"informTitle": "当天维护窗口", "startTime": DAY + " 11:00:00",
                                                 "endTime": DAY + " 18:00:00", "areaContent": "演示业务短暂中断"}]),
    }}
    monkeypatch.setattr(domain, "now", lambda: state["at"].isoformat(timespec="seconds"))

    def collect(mode, day, handover):
        assert mode == "demo"
        values = demo_supplemental(handover)
        values["online"]["data"] = values["online"]["data"][:7]
        if state["module"] is None:
            values.pop("maintenance")
        else:
            values["maintenance"] = deepcopy(state["module"])
        return values

    monkeypatch.setattr("backend.app.service.collect_supplemental", collect)
    return state


def create_evening(client):
    return create(client, "evening", "sample", day=DAY)


def move_to_evening(maintenance):
    maintenance["at"] = datetime(2026, 11, 9, 20, 0, tzinfo=CST)


def window(record):
    return record["snapshot"]["supplemental"].get("maintenance")


def version(client, record, revision=None):
    response = client.get("/api/handovers/{}/versions/{}".format(record["id"], revision or record["revision"]))
    assert response.status_code == 200, response.text
    return response.json()


def persisted(client, record):
    service = client.app.extensions["handover_service"]
    with service.store.connection() as connection:
        return service.store.get(connection, record["id"])


def test_collection_filters_before_snapshot_items_and_all_views_agree(client, maintenance):
    move_to_evening(maintenance)
    record = create_evening(client)
    assert window(record)["status"] == "ok" and window(record)["data"] == []
    assert "当天维护窗口" not in record["notice"] and "本次无维护通告" in record["notice"]
    assert next(item for item in record["snapshot"]["items"] if item["id"] == "maintenance-review")["detail"] == "本次共 0 条"
    summary = client.get("/api/handovers/{}/summary".format(record["id"])).json()
    assert summary["summary"]["groups"]["maintenance"]["record_total"] == 0
    assert summary["summary"]["groups"]["maintenance"]["total"] == 1
    assert window(summary) == window(version(client, record)) == window(record)
    assert len(record["snapshot"]["supplemental"]["online"]["data"]) == 7


def test_evening_keeps_next_morning_maintenance_through_preview_and_delivery(client, maintenance):
    move_to_evening(maintenance)
    maintenance["module"]["data"] = validate_info("maintenance", [
        {"informTitle": "次日凌晨维护", "startTime": "2026-11-10 01:00:00", "endTime": "2026-11-10 03:00:00"},
        {"informTitle": "接班前开始的维护", "startTime": "2026-11-10 08:59:59", "endTime": "2026-11-10 10:00:00"},
        {"informTitle": "下一白班维护", "startTime": "2026-11-10 09:00:00", "endTime": "2026-11-10 10:00:00"},
    ])
    record = create_evening(client)
    expected = ["次日凌晨维护", "接班前开始的维护"]
    assert [row["informTitle"] for row in window(record)["data"]] == expected
    summary = client.get("/api/handovers/{}/summary".format(record["id"])).json()
    assert summary["summary"]["groups"]["maintenance"]["record_total"] == 2
    assert window(version(client, record)) == window(record)

    maintenance["at"] = datetime(2026, 11, 10, 2, 0, tzinfo=CST)
    refreshed = action(client, record, "/refresh-maintenance")
    assert refreshed["revision"] == record["revision"]
    ready = action(client, explain(client, refreshed), "/submit")
    image = action(client, ready, "/deliveries/brief", {"image": PNG})
    pending = action(client, image, "/deliveries/notice")
    assert pending["phase"] == "PENDING_CONFIRM"
    assert [row["informTitle"] for row in window(pending)["data"]] == expected
    assert all(title in pending["notice"] for title in expected)
    assert "下一白班维护" not in pending["notice"]


@pytest.mark.parametrize("compact", [False, True])
def test_refresh_saves_new_version_without_recollecting_or_changing_other_content(client, maintenance, monkeypatch, compact):
    record = create_evening(client)
    person = record["snapshot"]["duty"]["outgoing"]["members"][0]
    record = action(client, record, "", {"picks": {"outgoing": member_key(person)}, "manuals": [manual()],
                    "exception_reasons": {item["id"]: "已核对日志，继续观察" for item in record["exception_items"]}}, method="PATCH")
    before = persisted(client, record)
    old_snapshot = version(client, record)
    service = client.app.extensions["handover_service"]
    monkeypatch.setattr(service, "collect", Mock(side_effect=AssertionError("refresh must reuse the saved source snapshot")))
    move_to_evening(maintenance)
    assert window(get(client, record)) == window(record)  # 读取不使用当前时钟重写历史。
    suffix = "?compact=true" if compact else ""
    refreshed = action(client, record, "/refresh-maintenance" + suffix)
    assert ("summary" in refreshed) is compact
    assert refreshed["revision"] == record["revision"] + 1 and refreshed["version"] == record["version"] + 1
    assert window(refreshed)["data"] == []
    after = persisted(client, record)
    for key in ("picks", "manuals", "exception_reasons", "brief_item_ids", "phase", "round", "checks", "notes"):
        assert after[key] == before[key]
    for key in ("raw", "duty", "requests", "exception_scope", "fetched_at"):
        assert after["snapshot"][key] == before["snapshot"][key]
    assert {key: value for key, value in after["snapshot"]["supplemental"].items() if key != "maintenance"} == {
        key: value for key, value in before["snapshot"]["supplemental"].items() if key != "maintenance"}
    assert [item["id"] for item in after["snapshot"]["items"]] == [item["id"] for item in before["snapshot"]["items"]]
    assert [item for item in after["snapshot"]["items"] if item["id"] != "maintenance-review"] == [
        item for item in before["snapshot"]["items"] if item["id"] != "maintenance-review"]
    assert version(client, record) == old_snapshot
    assert window(version(client, refreshed))["data"] == []
    again = action(client, refreshed, "/refresh-maintenance" + suffix)
    assert again["version"] == refreshed["version"] and again["revision"] == refreshed["revision"]
    assert persisted(client, record) == after
    assert action(client, record, "/refresh-maintenance", status=409)["error"]["code"] == "STALE_VERSION"


@pytest.mark.parametrize("phase", ["DRAFT", "READY"])
def test_submit_crossing_end_time_commits_revision_and_returns_conflict_without_sending(client, maintenance, phase):
    record = explain(client, create_evening(client))
    if phase == "READY":
        record = action(client, record, "/submit")
    move_to_evening(maintenance)
    failure = action(client, record, "/submit", status=409)
    assert failure["error"]["code"] == "MAINTENANCE_UPDATED"
    assert "重新核对预览" in failure["error"]["message"]
    refreshed = get(client, record)
    assert refreshed["phase"] == phase and refreshed["round"] == record["round"]
    assert refreshed["revision"] == record["revision"] + 1
    assert refreshed["version"] == record["version"] + 1
    assert window(refreshed)["data"] == [] and refreshed["delivery_history"] == []
    if phase == "READY":
        assert refreshed["last_submitted_revision"] == refreshed["revision"]
        assert domain.task_id(refreshed, "brief").endswith(":handover-" + str(record["round"]))
    prepared = action(client, refreshed, "/submit")
    assert prepared["phase"] == "READY" and prepared["revision"] == refreshed["revision"]
    assert prepared["round"] == record["round"] + (phase == "DRAFT")
    assert prepared["delivery_history"] == []


@pytest.mark.parametrize("phase", ["DRAFT", "READY"])
@pytest.mark.parametrize("operation", ["refresh-maintenance", "submit"])
def test_maintenance_change_preserves_edited_notice_across_context_change(client, maintenance, phase, operation):
    record = explain(client, create_evening(client))
    if phase == "READY":
        record = action(client, record, "/submit")
    text = "  手工交接文字\n维护窗口和业务情况需人工核对。\n"
    edited = edit(client, record, text)
    old_context = edited["notice_context"]
    move_to_evening(maintenance)
    result = action(client, edited, "/" + operation, status=409 if operation == "submit" else 200)
    if operation == "submit":
        assert "已保留手工编辑的文字" in result["error"]["message"]
    saved = get(client, edited)
    assert saved["notice"] == text and saved["notice_customized"] is True
    assert saved["notice_context"] != old_context
    assert "当天维护窗口" not in saved["notice_generated"]
    raw = persisted(client, edited)
    assert raw["notice_edits"][old_context] == raw["notice_edits"][saved["notice_context"]] == text
    assert "已保留手工编辑的文字" in saved["events"][-1]["message"]


@pytest.mark.parametrize("task", ["brief-success", "brief-failed", "notice-failed"])
def test_ready_with_any_existing_task_keeps_frozen_snapshot_for_refresh_submit_and_retry(client, maintenance, task):
    record = action(client, explain(client, create_evening(client)), "/submit")
    action(client, record, "/deliveries/brief", {"image": PNG, "failure_mode": "brief-failed" if task == "brief-failed" else "success"},
           status=502 if task == "brief-failed" else 200)
    record = get(client, record)
    if task == "notice-failed":
        action(client, record, "/deliveries/notice", {"failure_mode": "notice-failed"}, status=502)
        record = get(client, record)
    service = client.app.extensions["handover_service"]
    with service.store.connection() as connection:
        contents = [tuple(row) for row in connection.execute(
            "SELECT task_id,content,content_hash,group_id FROM deliveries WHERE handover_id=? ORDER BY rowid", (record["id"],))]
    move_to_evening(maintenance)
    refreshed = action(client, record, "/refresh-maintenance")
    assert (refreshed["version"], refreshed["revision"]) == (record["version"], record["revision"])
    assert window(refreshed) == window(record)
    prepared = action(client, refreshed, "/submit")
    assert prepared["version"] == record["version"] and prepared["notice"] == record["notice"]
    if task != "brief-success":
        retried = action(client, prepared, "/deliveries/" + ("notice" if task == "notice-failed" else "brief"))
        assert window(retried) == window(record) and retried["revision"] == record["revision"]
    with service.store.connection() as connection:
        assert [tuple(row) for row in connection.execute(
            "SELECT task_id,content,content_hash,group_id FROM deliveries WHERE handover_id=? ORDER BY rowid", (record["id"],))] == contents


def test_legacy_draft_notice_keeps_snapshot_and_receipt_after_maintenance_expires(client, maintenance, monkeypatch):
    record = create_evening(client)
    service = client.app.extensions["handover_service"]
    task = domain.task_id(record, "notice")
    content = "旧版本已经发送的草稿通知，保留原内容。"
    receipt = service.messenger.receipt(task, "legacy-demo-group")
    with service.store.connection(write=True) as connection:
        connection.execute(
            "INSERT INTO deliveries(task_id,handover_id,revision,stage,kind,status,content,content_hash,attempts,receipt,group_id,created_at,updated_at) "
            "VALUES(?,?,?,'draft-0','notice','success',?,?,1,?,'legacy-demo-group',?,?)",
            (task, record["id"], record["revision"], content, hashlib.sha256(content.encode()).hexdigest(),
             json.dumps(receipt), domain.now(), domain.now()))
    before = get(client, record)
    no_send = Mock(side_effect=AssertionError("successful draft notice must not be resent"))
    monkeypatch.setattr(service.messenger, "send_text", no_send)
    move_to_evening(maintenance)
    refreshed = action(client, before, "/refresh-maintenance")
    assert refreshed["version"] == before["version"] and refreshed["revision"] == before["revision"]
    assert window(refreshed) == window(before)
    assert refreshed["notice"] == content and refreshed["notice_editable"] is False
    assert refreshed["deliveries"] == before["deliveries"]
    duplicate = action(client, refreshed, "/deliveries/notice")
    assert duplicate["deliveries"]["notice"]["receipt"] == receipt
    assert duplicate["notice"] == content and duplicate["revision"] == before["revision"]
    no_send.assert_not_called()


@pytest.mark.parametrize("kind", ["brief", "notice"])
def test_first_delivery_rechecks_expiry_after_ready_and_commits_new_preview_without_sending(client, maintenance, monkeypatch, kind):
    record = action(client, explain(client, create_evening(client)), "/submit")
    service = client.app.extensions["handover_service"]
    before_snapshot = version(client, record)
    no_send = Mock(side_effect=AssertionError("expired preview must not be sent"))
    monkeypatch.setattr(service.messenger, "send_image", no_send)
    monkeypatch.setattr(service.messenger, "send_text", no_send)
    move_to_evening(maintenance)
    failure = action(client, record, "/deliveries/" + kind, {"image": PNG} if kind == "brief" else {}, status=409)
    assert failure["error"]["code"] == "MAINTENANCE_UPDATED"
    after = get(client, record)
    assert after["phase"] == "READY" and after["round"] == record["round"]
    assert after["revision"] == record["revision"] + 1 and after["version"] == record["version"] + 1
    assert after["last_submitted_revision"] == after["revision"]
    assert after["delivery_history"] == [] and after["deliveries"] == {"brief": None, "notice": None}
    assert window(after)["data"] == [] and version(client, record) == before_snapshot
    with service.store.connection() as connection:
        assert connection.execute("SELECT COUNT(*) FROM deliveries WHERE handover_id=?", (record["id"],)).fetchone()[0] == 0
    no_send.assert_not_called()


def test_new_notice_after_successful_image_uses_the_same_frozen_maintenance_snapshot(client, maintenance):
    record = action(client, explain(client, create_evening(client)), "/submit")
    image = action(client, record, "/deliveries/brief", {"image": PNG})
    expected_notice = image["notice"]
    assert "当天维护窗口" in expected_notice
    move_to_evening(maintenance)
    pending = action(client, image, "/deliveries/notice")
    assert pending["phase"] == "PENDING_CONFIRM" and pending["revision"] == image["revision"]
    assert window(pending) == window(image)
    assert pending["notice"] == expected_notice
    assert pending["deliveries"]["brief"] == image["deliveries"]["brief"]


@pytest.mark.parametrize("source", ["missing", "unconfigured", "no_data", "error", "empty", "invalid", "unchanged"])
def test_missing_unknown_empty_or_unchanged_maintenance_never_creates_a_revision(client, maintenance, source):
    if source == "missing":
        maintenance["module"] = None
    elif source in ("unconfigured", "no_data", "error"):
        maintenance["module"].update(status=source, data=None)
    elif source == "empty":
        maintenance["module"]["data"] = []
    elif source == "invalid":
        maintenance["module"]["data"][0]["endTime"] = "时间待核实"
    record = create_evening(client)
    if source != "unchanged":
        move_to_evening(maintenance)
    before = persisted(client, record)
    refreshed = action(client, record, "/refresh-maintenance")
    assert (refreshed["revision"], refreshed["version"]) == (record["revision"], record["version"])
    assert window(refreshed) == window(record)
    assert persisted(client, record) == before
    assert len(refreshed["versions"]) == 1


def test_rejected_refresh_archives_original_round_before_changing_maintenance(client, maintenance):
    pending = submit(client, create_evening(client))
    service = client.app.extensions["handover_service"]
    # 退回接口已退役；构造仍可能存在于升级库中的原始退回记录。
    with service.store.connection(write=True) as connection:
        raw = service.store.get(connection, pending["id"])
        raw.update(phase="REJECTED", deadline=None, rejection={"category": "需补充", "reason": "旧轮次继续核对"})
        service.reminders.stop(connection, raw)
        service.store.save(connection, raw)
    rejected = get(client, pending)
    move_to_evening(maintenance)
    refreshed = action(client, rejected, "/refresh-maintenance")
    assert refreshed["phase"] == "REJECTED" and window(refreshed)["data"] == []
    archive = client.get("/api/handovers/{}/rounds/{}".format(pending["id"], pending["round"])).json()
    assert window(archive) == window(rejected)
    assert archive["revision"] == rejected["revision"]
    assert refreshed["delivery_history"] == rejected["delivery_history"]


@pytest.mark.parametrize("phase", ["PENDING_CONFIRM", "CONFIRMED"])
def test_closed_or_receiving_record_cannot_refresh_and_history_does_not_expire(client, maintenance, phase):
    pending = submit(client, create_evening(client))
    record = action(client, check_remaining(client, pending), "/confirm") if phase == "CONFIRMED" else pending
    before = persisted(client, record)
    move_to_evening(maintenance)
    assert action(client, record, "/refresh-maintenance", status=409)["error"]["code"] == "INVALID_STATE"
    assert window(get(client, record)) == window(version(client, record)) == window(record)
    assert persisted(client, record) == before
