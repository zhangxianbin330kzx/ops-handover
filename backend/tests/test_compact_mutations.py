from uuid import uuid4

import pytest
from backend.tests.client import TestClient

from backend.app import domain
from backend.app.config import Settings
from backend.app.integrations.duty import member_key
from backend.app.main import create_app
from backend.tests.test_handover_api import historical_rejection, PNG, action, create, get, manual, start
from backend.tests.test_notice_editing import RecordingMessenger


@pytest.fixture
def client(tmp_path):
    with TestClient(create_app(Settings(database=tmp_path / "compact.sqlite3", environment="test"))) as client:
        yield client


def assert_projection(record, compact):
    assert {"id", "version", "revision", "phase", "notice", "notice_context", "deliveries", "people"} <= record.keys()
    if compact:
        assert "summary" in record
        assert not {"raw", "items"} & record["snapshot"].keys()
        assert not {"items", "events", "delivery_history"} & record.keys()
        assert all(not {"snapshot", "items", "checks", "notes"} & row.keys() for row in record["round_history"])
    else:
        assert {"raw", "items"} <= record["snapshot"].keys()
        assert {"items", "events", "delivery_history"} <= record.keys()
        assert "summary" not in record


def test_summary_does_not_mix_pre_send_phase_with_post_send_receipt(client, monkeypatch):
    ready = start(client, create(client))
    ready = action(client, ready, "/deliveries/brief", {"image": PNG})
    service = client.app.extensions["handover_service"]
    read_record = service.read_record

    # Complete the notice on a separate connection between the two summary reads.
    def finish_notice_after_read(connection, handover_id):
        record = read_record(connection, handover_id)
        monkeypatch.setattr(service, "read_record", read_record)
        action(client, ready, "/deliveries/notice")
        return record

    monkeypatch.setattr(service, "read_record", finish_notice_after_read)
    before = service.get(ready["id"], summary=True)
    after = service.get(ready["id"], summary=True)
    assert (before["phase"], before["deliveries"]["notice"]) == ("READY", None)
    assert (after["phase"], after["deliveries"]["notice"]["status"]) == ("PENDING_CONFIRM", "success")


@pytest.mark.parametrize("suffix,compact", [("", False), ("?compact=false", False), ("?compact=true", True)])
def test_mutation_response_projection_preserves_complete_lifecycle(client, suffix, compact):
    response = client.post("/api/handovers" + suffix, json={
        "request_id": str(uuid4()), "handover": "evening", "handover_date": "2026-11-01", "scenario": "demo30",
    })
    assert response.status_code == 201, response.text
    record = response.json()
    assert_projection(record, compact)
    assert record["phase"] == "DRAFT" and record["revision"] == 1
    person = record["snapshot"]["duty"]["outgoing"]["members"][0]
    picks = {"outgoing": member_key(person)}
    record = action(client, record, suffix, {"picks": picks, "manuals": [manual("补充跟进")]}, method="PATCH")
    assert_projection(record, compact)
    assert record["revision"] == 2 and record["picks"] == picks and len(record["manuals"]) == 1
    notice = "  已编辑交班通知。\n保留正文原文。  "
    record = action(client, record, "/notice" + suffix, {"context": record["notice_context"], "content": notice}, method="PUT")
    # Notice editing already returned summary before compact support was added elsewhere.
    assert_projection(record, True)
    assert record["notice"] == notice and record["notice_customized"] is True
    record = action(client, record, "/recollect" + suffix)
    assert_projection(record, compact)
    assert record["revision"] == 3 and record["picks"] == picks and len(record["manuals"]) == 1
    assert record["notice_customized"] is False
    record = start(client, record, suffix)
    assert_projection(record, compact)
    assert record["phase"] == "READY" and record["round"] == 1
    record = action(client, record, "/deliveries/brief" + suffix, {"image": PNG})
    assert_projection(record, compact)
    assert record["phase"] == "READY" and record["deliveries"]["brief"]["status"] == "success"
    duplicate = action(client, record, "/deliveries/brief" + suffix)
    assert_projection(duplicate, compact)
    assert duplicate["version"] == record["version"]
    assert duplicate["deliveries"]["brief"] == record["deliveries"]["brief"]
    record = action(client, duplicate, "/deliveries/notice" + suffix)
    assert_projection(record, compact)
    assert record["phase"] == "PENDING_CONFIRM" and record["deadline"]
    notice_task = record["deliveries"]["notice"]["task_id"]
    record = historical_rejection(client, record, "请补充处理说明", category="信息不完整", compact=compact)
    assert_projection(record, compact)
    assert record["phase"] == "REJECTED" and record["rejection"]["reason"] == "请补充处理说明"
    assert record["deliveries"]["notice"] is None
    if compact:
        assert record["summary"]["total"] == 121
    archive = client.get(f"/api/handovers/{record['id']}/rounds/1").json()
    assert archive["archive_reason"] == "rejected" and archive["phase"] == "REJECTED"
    assert len(archive["items"]) == 121 and len(archive["snapshot"]["raw"]["alerts"]) == 30
    assert archive["manuals"] == record["manuals"] and archive["picks"] == picks
    full = get(client, record)
    assert full["notice"] == record["notice"]
    assert any(delivery["task_id"] == notice_task for delivery in full["delivery_history"])


def test_compact_create_reuses_request_identity_and_preserves_default_shape(client):
    body = {"request_id": str(uuid4()), "handover": "evening", "handover_date": "2026-11-01", "scenario": "demo30"}
    first_response = client.post("/api/handovers?compact=true", json=body)
    assert first_response.status_code == 201, first_response.text
    first = first_response.json()
    repeated_response = client.post("/api/handovers?compact=true", json=body)
    assert repeated_response.status_code == 201, repeated_response.text
    repeated = repeated_response.json()
    assert_projection(repeated, True)
    assert (repeated["id"], repeated["version"], repeated["revision"]) == (first["id"], first["version"], first["revision"])
    full = client.post("/api/handovers", json=body).json()
    assert_projection(full, False)
    assert full["id"] == first["id"] and full["notice"] == first["notice"]
    conflict = client.post("/api/handovers?compact=true", json={**body, "handover": "morning"})
    assert conflict.status_code == 409 and conflict.json()["error"]["code"] == "IDEMPOTENCY_CONFLICT"
    assert len(client.get("/api/handovers").json()) == 1


def test_compact_mutations_keep_version_and_phase_guards(client):
    original = create(client)
    updated = action(client, original, "?compact=true", {"manuals": [manual()]}, method="PATCH")
    for suffix, method in (("?compact=true", "PATCH"), ("/recollect?compact=true", "POST"), ("/submit?compact=true", "POST")):
        error = action(client, original, suffix, method=method, status=409)
        assert error["error"]["code"] == "STALE_VERSION"
    assert get(client, original)["version"] == updated["version"]
    ready = start(client, updated, "?compact=true")
    error = action(client, ready, "/confirm?compact=true", status=409)
    assert error["error"]["code"] == "INVALID_STATE"
    assert get(client, ready)["phase"] == "READY" and get(client, ready)["round_history"] == []


def test_compact_delivery_retry_and_duplicate_keep_original_content_and_target(tmp_path, monkeypatch):
    sender = RecordingMessenger("failed")
    settings = Settings(database=tmp_path / "retry.sqlite3", environment="test")
    with TestClient(create_app(settings, messenger=sender)) as client:
        record = start(client, create(client), "?compact=true")
        record = action(client, record, "/deliveries/brief?compact=true", {"image": PNG})
        content = "  固定推送原文\n勿随模板变化。  "
        record = action(client, record, "/notice", {"context": record["notice_context"], "content": content}, method="PUT")
        action(client, record, "/deliveries/notice?compact=true", status=502)
        failed = client.get(f"/api/handovers/{record['id']}/summary").json()
        task = failed["deliveries"]["notice"]["task_id"]
        target = failed["deliveries"]["notice"]["group_id"]
        monkeypatch.setattr(domain, "notice", lambda record, mode: "新模板不能覆盖已有任务")
        response = client.put("/api/settings/push", json={"expected_version": 0, "group_id": "0009876543210123456789"})
        assert response.status_code == 200
        sender.outcome = "success"
        sent = action(client, failed, "/deliveries/notice?compact=true")
        assert_projection(sent, True)
        assert sent["phase"] == "PENDING_CONFIRM" and sent["notice"] == content
        assert sent["notice_generated"] == "新模板不能覆盖已有任务"
        assert sent["deliveries"]["notice"]["task_id"] == task
        assert sent["deliveries"]["notice"]["attempts"] == 2
        duplicate = action(client, sent, "/deliveries/notice?compact=true")
        assert_projection(duplicate, True)
        assert duplicate["version"] == sent["version"] and duplicate["notice"] == content
        assert duplicate["deliveries"]["notice"] == sent["deliveries"]["notice"]
        assert sender.texts == [(content, target), (content, target)]
