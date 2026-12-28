from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from threading import Event

import pytest
from backend.tests.client import TestClient

from backend.app import domain
from backend.app.config import Settings
from backend.app.errors import DeliveryRejected
from backend.app.integrations.messaging import SimulatedMessenger
from backend.app.main import create_app
from backend.app.models import PushDelivery
from backend.tests.test_handover_api import check_remaining, historical_rejection, PNG, action, create, explain, get, manual, start, submit


class RecordingMessenger(SimulatedMessenger):
    def __init__(self, outcome="success"):
        self.outcome = outcome
        self.texts = []

    def send_text(self, text, **kwargs):
        self.texts.append((text, kwargs["group_id"]))
        if self.outcome == "failed":
            raise DeliveryRejected("测试网关明确拒绝")
        if self.outcome == "unknown":
            raise TimeoutError("test response lost")
        return super().send_text(text, **kwargs)


@pytest.fixture
def settings(tmp_path):
    return Settings(database=tmp_path / "ops.sqlite3", environment="test")


@pytest.fixture
def client(settings):
    with TestClient(create_app(settings)) as client:
        yield client


def edit(client, record, content, *, context=None, version=None, status=200):
    response = client.put(f"/api/handovers/{record['id']}/notice", json={
        "expected_version": record["version"] if version is None else version,
        "context": record["notice_context"] if context is None else context,
        "content": content,
    })
    assert response.status_code == status, response.text
    return response.json()


def stored(client, record):
    service = client.app.extensions['handover_service']
    with service.store.connection() as connection:
        return service.store.get(connection, record["id"])


def ready(client, record):
    record = start(client, record)
    return action(client, record, "/deliveries/brief", {"image": PNG})


def test_draft_edit_survives_submit_and_the_gateway_receives_exact_saved_text(settings):
    sender = RecordingMessenger()
    content = "  【手动修订】\n请夜班核实 ORDER 告警。\n\n@ 字样仅作为正文保留。\n"
    with TestClient(create_app(settings, messenger=sender)) as client:
        initial = explain(client, create(client))
        assert initial["notice_context"] == "v2:handover-1"
        assert initial["notice"] == initial["notice_generated"]
        assert "📌 待接班确认" in initial["notice"] and "第 1 轮" not in initial["notice"]
        assert initial["notice_editable"] is True and initial["notice_customized"] is False
        edited = edit(client, initial, content)
        assert edited["notice"] == content
        assert edited["notice_customized"] is True
        assert edited["version"] == initial["version"] + 1
        assert edited["revision"] == initial["revision"]
        assert edited["round"] == initial["round"]
        assert edited["checks"] == initial["checks"] and edited["notes"] == initial["notes"]
        assert sender.texts == []
        prepared = ready(client, edited)
        assert prepared["notice_context"] == edited["notice_context"]
        assert prepared["notice_generated"] == initial["notice_generated"]
        assert prepared["notice"] == content and prepared["notice_editable"] is True
        sent = action(client, prepared, "/deliveries/notice")
        assert sender.texts == [(content, sender.group_id)]
        assert sent["notice"] == content
        assert sent["notice_context"] == edited["notice_context"]
        assert sent["notice_editable"] is False and sent["notice_lock_reason"]
        with client.app.extensions['handover_service'].store.connection() as connection:
            row = connection.execute("SELECT content,content_hash FROM deliveries WHERE kind='notice'").fetchone()
            assert row["content"] == content
            assert row["content_hash"] == hashlib.sha256(content.encode()).hexdigest()


def test_notice_edits_persist_across_restart_and_null_restores_generation(settings):
    with TestClient(create_app(settings)) as client:
        original = create(client)
        edited = edit(client, original, "保存后刷新仍可继续编辑\n第二行")
    with TestClient(create_app(settings)) as client:
        restored = get(client, edited)
        assert restored["notice"] == edited["notice"]
        assert restored["notice_customized"] is True
        reset = edit(client, restored, None)
        assert reset["notice"] == reset["notice_generated"] == original["notice_generated"]
        assert reset["notice_customized"] is False
        assert reset["revision"] == original["revision"]
        assert reset["version"] == edited["version"] + 1
        assert stored(client, reset)["notice_edits"] == {}
        full = get(client, reset)
        assert full["delivery_history"] == []
        assert [event["message"] for event in full["events"]][-2:] == [
            "v1:handover-1 消息正文已编辑保存。", "v1:handover-1 消息正文已恢复自动生成。",
        ]


@pytest.mark.parametrize("content", ["", "  ", "\t\n\r", 123, True, 1.5, {}, [], "字" * 100001])
def test_invalid_content_is_rejected_without_changing_state(client, content):
    record = create(client)
    edit(client, record, content, status=422)
    assert get(client, record)["version"] == record["version"]
    assert stored(client, record)["notice_edits"] == {}


def test_content_is_required_and_one_hundred_thousand_characters_are_preserved(client):
    record = create(client)
    response = client.put(f"/api/handovers/{record['id']}/notice", json={
        "expected_version": record["version"], "context": record["notice_context"],
    })
    assert response.status_code == 422
    content = "字" * 100000
    saved = edit(client, record, content)
    assert saved["notice"] == content


def test_context_and_version_both_protect_against_stale_editor_writes(client):
    first = edit(client, create(client), "原编辑内容")
    second = action(client, first, "/recollect")
    error = edit(client, second, "旧上下文覆盖", context=first["notice_context"], status=409)
    assert error["error"]["code"] == "STALE_NOTICE_CONTEXT"
    error = edit(client, second, "旧版本覆盖", version=first["version"], status=409)
    assert error["error"]["code"] == "STALE_VERSION"
    assert get(client, second)["version"] == second["version"]
    assert second["notice_customized"] is False


def test_concurrent_editors_cannot_overwrite_each_others_saved_text(client):
    record = create(client)
    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(lambda text: client.put(f"/api/handovers/{record['id']}/notice", json={
            "expected_version": record["version"], "context": record["notice_context"], "content": text,
        }), ("第一位编辑", "另一位编辑")))
    assert sorted(result.status_code for result in results) == [200, 409]
    winner = next(result.json() for result in results if result.status_code == 200)
    assert get(client, record)["notice"] == winner["notice"]
    assert stored(client, record)["notice_edits"] == {record["notice_context"]: winner["notice"]}


@pytest.mark.parametrize("with_note", [False, True])
def test_handover_rejection_new_round_and_confirmation_have_independent_messages(client, with_note):
    draft = edit(client, explain(client, create(client)), "第一轮交班修订正文")
    first = submit(client, draft)
    rejected = historical_rejection(client, first, "请补充说明")
    assert rejected["notice_context"] == "v2:rejected-1"
    assert rejected["notice_customized"] is False
    assert "请补充说明" in rejected["notice"]
    error = edit(client, rejected, "不能覆盖退回正文", context=first["notice_context"], status=409)
    assert error["error"]["code"] == "STALE_NOTICE_CONTEXT"
    rejected = edit(client, rejected, "单独修订的退回通知")
    rejected = action(client, rejected, "/deliveries/notice")
    second = action(client, rejected, "/submit")
    assert second["notice_context"] == "v2:handover-2"
    assert second["notice_customized"] is False
    assert "交接已重新提交" in second["notice"] and "第 2 轮" not in second["notice"]
    second = action(client, second, "/deliveries/brief", {"image": PNG})
    second = edit(client, second, "第二轮独立交班正文")
    second = action(client, second, "/deliveries/notice")
    checked = check_remaining(client, second)
    if with_note:
        checked = action(client, checked, "/checks", {"item_id": checked["items"][0]["id"], "note": "保留核对批注"}, method="PATCH")
    confirmed = action(client, checked, "/confirm")
    stage = "confirmed_with_note" if with_note else "confirmed"
    assert confirmed["notice_context"] == f"v2:{stage}-2"
    assert confirmed["notice_customized"] is False
    immutable = stored(client, confirmed)
    closed = edit(client, confirmed, "最终闭环文字，可独立编辑")
    after = stored(client, closed)
    for key in ("revision", "round", "phase", "snapshot", "picks", "manuals", "checks", "notes", "confirmed_at", "deadline"):
        assert after[key] == immutable[key], key
    assert after["version"] == immutable["version"] + 1
    assert after["notice_edits"] == {
        "v2:handover-1": "第一轮交班修订正文", "v2:rejected-1": "单独修订的退回通知",
        "v2:handover-2": "第二轮独立交班正文", f"v2:{stage}-2": "最终闭环文字，可独立编辑",
    }
    for suffix in ("", "/summary", "/rounds/1", "/rounds/2"):
        value = client.get(f"/api/handovers/{closed['id']}" + suffix).json()
        assert "notice_edits" not in value
        assert all("notice_edits" not in item for item in value.get("round_history", []))


def test_business_edit_and_recollection_start_new_message_scopes(client):
    initial = edit(client, create(client), "业务修改前的文字")
    modified = action(client, initial, "", {"manuals": [manual()]}, method="PATCH")
    assert modified["notice_context"] == "v2:handover-1"
    assert modified["notice_customized"] is False
    assert modified["notice"] != initial["notice"]
    modified = edit(client, modified, "重新采集前的文字")
    recollected = action(client, modified, "/recollect")
    assert recollected["notice_context"] == "v3:handover-1"
    assert recollected["notice_customized"] is False
    assert stored(client, recollected)["notice_edits"] == {
        "v1:handover-1": "业务修改前的文字", "v2:handover-1": "重新采集前的文字",
    }


@pytest.mark.parametrize("outcome", ["success", "failed", "unknown"])
def test_every_created_notice_task_locks_editing_and_reset(settings, outcome):
    sender = RecordingMessenger(outcome)
    with TestClient(create_app(settings, messenger=sender)) as client:
        record = edit(client, explain(client, create(client)), "推送任务固定原文")
        record = ready(client, record)
        action(client, record, "/deliveries/notice", status=200 if outcome == "success" else 502)
        locked = get(client, record)
        assert locked["notice"] == "推送任务固定原文"
        assert locked["notice_editable"] is False and locked["notice_lock_reason"]
        assert locked["notice_customized"] is True
        for content in ("不能再改", None):
            error = edit(client, locked, content, status=409)
            assert error["error"]["code"] == "MESSAGE_LOCKED"
        assert get(client, record)["version"] == locked["version"]
        if outcome == "success":
            action(client, locked, "/deliveries/notice")
        elif outcome == "unknown":
            error = action(client, locked, "/deliveries/notice", status=409)
            assert error["error"]["code"] == "DELIVERY_UNCERTAIN"
        assert len(sender.texts) == 1


def test_failed_task_retries_original_text_and_target_even_if_generator_and_default_change(settings, monkeypatch):
    sender = RecordingMessenger("failed")
    with TestClient(create_app(settings, messenger=sender)) as client:
        record = ready(client, create(client))
        original = record["notice"]
        action(client, record, "/deliveries/notice", status=502)
        failed = get(client, record)
        old_target = failed["deliveries"]["notice"]["group_id"]
        monkeypatch.setattr(domain, "notice", lambda record, mode: "模板已改变，不能替换旧任务正文")
        assert client.put("/api/settings/push", json={"expected_version": 0, "group_id": "0009876543210123456789"}).status_code == 200
        saved = get(client, failed)
        assert saved["notice"] == original
        assert saved["notice_generated"] == "模板已改变，不能替换旧任务正文"
        sender.outcome = "success"
        sent = action(client, saved, "/deliveries/notice")
        assert sender.texts == [(original, old_target), (original, old_target)]
        assert sent["notice"] == original
        assert sent["deliveries"]["notice"]["attempts"] == 2


def test_edit_cannot_race_an_in_flight_notice_task(settings):
    started, release = Event(), Event()

    class SlowMessenger(RecordingMessenger):
        def send_text(self, text, **kwargs):
            started.set()
            assert release.wait(5)
            return super().send_text(text, **kwargs)

    sender = SlowMessenger()
    with TestClient(create_app(settings, messenger=sender)) as client:
        record = ready(client, edit(client, explain(client, create(client)), "开始发送前保存的原文"))
        with ThreadPoolExecutor(max_workers=1) as executor:
            future = executor.submit(lambda: action(client, record, "/deliveries/notice"))
            try:
                assert started.wait(5)
                pending = get(client, record)
                assert pending["deliveries"]["notice"]["status"] == "sending"
                with TestClient(create_app(settings, messenger=sender)) as peer:
                    assert get(peer, record)["deliveries"]["notice"]["status"] == "sending"

                assert pending["notice_editable"] is False
                error = edit(client, pending, "并发覆盖", status=409)
                assert error["error"]["code"] == "MESSAGE_LOCKED"
            finally:
                release.set()
            sent = future.result()
        assert sent["notice"] == "开始发送前保存的原文"
        assert sender.texts[0][0] == sent["notice"]


def test_draft_notice_cannot_send_before_submission(client):
    record = edit(client, explain(client, create(client)), "草稿可编辑但不能直接发出")
    error = action(client, record, "/deliveries/notice", status=409)
    assert error["error"]["code"] == "MESSAGE_NOT_READY"
    assert get(client, record)["version"] == record["version"]
    assert get(client, record)["delivery_history"] == []


def test_legacy_successful_draft_notice_is_displayed_and_never_resent(settings):
    sender = RecordingMessenger()
    with TestClient(create_app(settings, messenger=sender)) as client:
        record = create(client)
        task = domain.task_id(record, "notice")
        content = "旧版已经发送的草稿原文，保留历史。"
        receipt = sender.receipt(task, "legacy-demo-group")
        with client.app.extensions['handover_service'].store.connection(write=True) as connection:
            connection.execute(
                "INSERT INTO deliveries(task_id,handover_id,revision,stage,kind,status,content,content_hash,attempts,receipt,group_id,created_at,updated_at) "
                "VALUES(?,?,1,'draft-0','notice','success',?,?,1,?,'legacy-demo-group',?,?)",
                (task, record["id"], content, hashlib.sha256(content.encode()).hexdigest(), json.dumps(receipt), domain.now(), domain.now()))
        saved = get(client, record)
        assert saved["notice"] == content and saved["notice_editable"] is False
        duplicate = action(client, saved, "/deliveries/notice")
        assert duplicate["deliveries"]["notice"]["receipt"] == receipt
        assert duplicate["notice"] == content
        assert sender.texts == []


def test_existing_record_without_notice_edits_is_compatible_and_only_current_text_is_returned(client):
    record = create(client)
    with client.app.extensions['handover_service'].store.connection(write=True) as connection:
        old = client.app.extensions['handover_service'].store.get(connection, record["id"])
        old.pop("notice_edits")
        connection.execute("UPDATE handovers SET body=? WHERE id=?", (json.dumps(old), record["id"]))
    saved = edit(client, get(client, record), "旧记录新增本阶段编辑")
    assert saved["notice"] == "旧记录新增本阶段编辑"
    assert stored(client, saved)["notice_edits"] == {saved["notice_context"]: saved["notice"]}
    assert "notice_edits" not in saved and "notice_edits" not in get(client, saved)

@pytest.mark.parametrize("kind", ["brief", "notice"])
def test_interrupted_manual_push_is_unknown_after_restart_without_replay(settings, monkeypatch, kind):
    sender = RecordingMessenger()
    sent = []
    with TestClient(create_app(settings, messenger=sender)) as client:
        record = start(client, create(client))
        if kind == "notice":
            record = action(client, record, "/deliveries/brief", {"image": PNG})
        def interrupted(payload, **kwargs):
            sent.append(kwargs["task_id"])
            raise SystemExit("simulate worker exit before receipt persistence")
        monkeypatch.setattr(sender, "send_image" if kind == "brief" else "send_text", interrupted)
        body = PushDelivery(expected_version=record["version"], image=PNG if kind == "brief" else None)
        with pytest.raises(SystemExit):
            client.app.extensions["handover_service"].push(record["id"], kind, body)
    with TestClient(create_app(settings, messenger=sender)) as client:
        restored = get(client, record)
        task = restored["deliveries"][kind]
        assert (task["status"], task["attempts"], task["receipt"]) == ("unknown", 1, None)
        assert restored["phase"] == "READY"
        error = action(client, restored, "/deliveries/" + kind, status=409)
        assert error["error"]["code"] == "DELIVERY_UNCERTAIN"
        if kind == "brief":
            action(client, restored, "/deliveries/notice", status=409)
        updated = action(client, restored, "/recollect")
        assert updated["phase"] == "DRAFT" and updated["revision"] == restored["revision"] + 1
        assert sent == [task["task_id"]]
