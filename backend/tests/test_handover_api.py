import json
from pathlib import Path
from uuid import uuid4

import pytest
from backend.tests.client import TestClient

from backend.app.config import PROJECT, Settings
from backend.app.integrations.duty import A_POST, DISPATCH_POST, SampleDutyProvider, member_key
from backend.app.integrations.messaging import SimulatedMessenger
from backend.app.main import create_app

PNG = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+j5XQAAAAASUVORK5CYII="


@pytest.fixture
def settings(tmp_path):
    return Settings(database=tmp_path / "ops.sqlite3", environment="test")


@pytest.fixture
def client(settings):
    with TestClient(create_app(settings)) as client:
        yield client


def production_app(settings, *, messenger=None):
    """显式生产模式测试替身；不读取样例文件，不调用外网。"""
    class Collector:
        source = "upstream"

        def collect(self, key, day, handover, scenario):
            return []

    class Duty:
        source = "upstream"

        def roster(self, day, handover_date, scenario):
            return {shift: [{"teamName": A_POST, "userName": "测试值班", "userAccount": shift,
                             "mobilePhone": "test-phone"}] for shift in ("day_shift", "night_shift")}

    return create_app(settings, collector=Collector(), duty_provider=Duty(), messenger=messenger)


class EmptyBusinessDutyProvider:
    """空业务流程仍用合法样例排班；空排班门禁由独立测试显式构造。"""
    source = "sample"

    def __init__(self, provider):
        self.provider = provider

    def roster(self, day, handover_date, scenario):
        return self.provider.roster(day, handover_date, "sample" if scenario == "empty" else scenario)


def create(client, handover="morning", scenario="empty", day="2026-11-01", request_id=None):
    service = client.app.extensions["handover_service"]
    if scenario == "empty" and isinstance(service.duty_provider, SampleDutyProvider):
        service.duty_provider = EmptyBusinessDutyProvider(service.duty_provider)
    response = client.post("/api/handovers", json={"request_id": request_id or str(uuid4()), "handover": handover, "scenario": scenario, "handover_date": day})
    assert response.status_code == 201, response.text
    return response.json()


def action(client, record, name, fields=None, method="POST", status=200):
    response = client.request(method, "/api/handovers/" + record["id"] + name,
                              json={"expected_version": record["version"], **(fields or {})})
    assert response.status_code == status, response.text
    return response.json()


def historical_rejection(client, record, reason, category="需补充材料", compact=False):
    """Seed a pre-retirement rejection to exercise archived rounds and resubmission."""
    service = client.app.extensions["handover_service"]
    with service.store.connection(write=True) as connection:
        saved = service.store.get(connection, record["id"])
        assert saved["phase"] == "PENDING_CONFIRM"
        saved["snapshot"]["items"] = [item for item in saved["snapshot"]["items"] if item["key"] not in ("batch", "maintenance", "alert_events", "rights")]
        for key in ("maintenance", "alert_events"):
            saved["snapshot"]["supplemental"].pop(key, None)
        service.reminders.stop(connection, saved)
        saved.update(phase="REJECTED", deadline=None, rejection={"category": category, "reason": reason})
        service.store.save(connection, saved, f"第 {saved['round']} 轮退回。{category}：{reason}")
        service.store.archive_round(connection, saved, "rejected")
    return service.get(record["id"], summary=compact)


def get(client, record):
    return client.get("/api/handovers/" + record["id"]).json()


def explain(client, record):
    missing = {item["id"]: "本地测试：已核实原因" for item in record["exception_items"] if not item["reason"]}
    return action(client, record, "", {"exception_reasons": missing}, method="PATCH") if missing else record


def start(client, record, suffix=""):
    return action(client, explain(client, record), "/submit" + suffix)


def submit(client, record):
    record = start(client, record)
    record = action(client, record, "/deliveries/brief", {"image": PNG})
    record = action(client, record, "/deliveries/notice")
    assert record["phase"] == "PENDING_CONFIRM"
    return record


def check_remaining(client, record, skip=()):
    items = [i for i in record["items"] if i["key"] not in skip]
    ids = [i["id"] for i in items if i["key"] != "rights"]
    if ids:
        record = action(client, record, "/checks/bulk", {"group": "all", "item_ids": ids, "checked": True})
    for item in items:
        if item["key"] == "rights":
            record = action(client, record, "/checks", {"item_id": item["id"], "checked": True}, method="PATCH")
    return record


def manual(title="跟进事项"):
    return {"title": title, "owner": "测试责任人", "sys": "ORDER", "note": "请继续跟进"}


@pytest.mark.parametrize("handover,previous", [("morning", "2026-10-31"), ("evening", "2026-11-01")])
def test_handover_pairing_and_source_scope(client, handover, previous):
    record = create(client, handover, "sample")
    duty = record["snapshot"]["duty"]
    assert duty["outgoing"]["duty_date"] == previous
    assert duty["incoming"]["duty_date"] == "2026-11-01"
    assert duty["outgoing"]["person"]["teamName"] == DISPATCH_POST
    assert "changes" in record["snapshot"]["raw"]
    assert "【变更交接】" in record["notice"]
    assert record["notice"].startswith("【OPS运维团队值班交接简报】")


def test_manual_role_choice_and_supplements_are_saved_in_versions(client):
    record = create(client, scenario="sample")
    dispatch = next(person for person in record["snapshot"]["duty"]["outgoing"]["members"] if person["teamName"] == DISPATCH_POST)
    saved = action(client, record, "", {"picks": {"outgoing": member_key(dispatch)}, "manuals": [manual()]}, method="PATCH")
    assert saved["revision"] == 2
    assert saved["people"]["outgoing"]["source"].endswith("调度")
    assert "调度）\n👤 接班人：" in saved["notice"]
    assert get(client, saved)["manuals"] == saved["manuals"]
    old = client.get(f"/api/handovers/{record['id']}/versions/1").json()
    assert old["picks"] == {} and old["manuals"] == []
    recollected = action(client, saved, "/recollect")
    assert recollected["manuals"] == saved["manuals"]
    assert recollected["picks"] == saved["picks"]


def test_only_dispatch_is_a_normal_default(tmp_path):
    for filename in ("当天值班接口返回示例.json", "前一天值班接口返回示例.json"):
        payload = json.loads((PROJECT / "data" / filename).read_text())
        (tmp_path / filename).write_text(json.dumps({shift: [row for row in people if row["teamName"] == DISPATCH_POST] for shift, people in payload.items()}))
    with TestClient(create_app(Settings(database=tmp_path / "test.sqlite3", data_dir=tmp_path))) as client:
        record = create(client, scenario="sample")
        assert all(person["kind"] == "ok" and person["source"].endswith("调度") for person in record["people"].values())
        assert "待指定" not in record["notice"]


@pytest.mark.parametrize("members,note", [
    ([{"teamName": A_POST, "userName": "甲"}, {"teamName": A_POST, "userName": "乙"}], "A 岗有 2 人"),
    ([{"teamName": DISPATCH_POST, "userName": "甲"}, {"teamName": DISPATCH_POST, "userName": "乙"}], "调度有 2 人"),
    ([], "本班未排人员"),
])
def test_ambiguous_or_empty_duty_requires_selection(tmp_path, members, note):
    (tmp_path / "当天值班接口返回示例.json").write_text(json.dumps({"day_shift": members, "night_shift": members}))
    with TestClient(create_app(Settings(database=tmp_path / "test.sqlite3", data_dir=tmp_path))) as client:
        record = create(client, "evening", "sample")
        assert record["people"]["outgoing"]["kind"] == "pending"
        assert note in record["people"]["outgoing"]["source"]


def test_invalid_member_and_stale_editor_are_rejected(client):
    record = create(client)
    action(client, record, "", {"picks": {"outgoing": "不在排班|fake"}}, method="PATCH", status=422)
    saved = action(client, record, "", {"manuals": [manual()]}, method="PATCH")
    action(client, record, "", {"manuals": [manual("旧页面覆盖")]}, method="PATCH", status=409)
    assert get(client, record)["manuals"] == saved["manuals"]


def test_create_is_idempotent_and_rejects_reused_key_with_other_parameters(client):
    key = str(uuid4())
    first = create(client, request_id=key)
    assert create(client, request_id=key)["id"] == first["id"]
    response = client.post("/api/handovers", json={"request_id": key, "handover": "evening"})
    assert response.status_code == 409
    assert len(client.get("/api/handovers").json()) == 1


@pytest.mark.parametrize("scenario", ["partial", "failed"])
def test_failed_collection_blocks_submission_and_never_becomes_empty_success(client, scenario):
    record = create(client, scenario=scenario)
    assert any(row["status"] == "error" for row in record["snapshot"]["requests"])
    assert "待核实" in record["notice"]
    action(client, record, "/submit", status=422)
    action(client, record, "/deliveries/brief", {"image": PNG}, status=422)


def test_state_guards_and_bulk_inspection_checking(client):
    record = create(client, scenario="sample")
    action(client, record, "/confirm", status=409)
    action(client, record, "/checks/bulk", {"group": "all", "checked": True, "item_ids": [record["items"][0]["id"]]}, status=409)
    record = submit(client, record)
    action(client, record, "", {"manuals": [manual()]}, method="PATCH", status=409)
    inspections = [item for item in record["items"] if item["key"] == "inspection"]
    record = action(client, record, "/checks/bulk", {"group": "inspection", "item_ids": [i["id"] for i in inspections], "checked": True})
    assert inspections and all(record["checks"][item["id"]] for item in inspections)
    action(client, record, "/confirm", status=422)
    record = check_remaining(client, record)
    record = action(client, record, "/checks", {"item_id": record["items"][0]["id"], "note": "交班人请跟进，接班人已知悉。"}, method="PATCH")
    record = action(client, record, "/confirm")
    assert record["phase"] == "CONFIRMED_WITH_NOTE"
    assert record["notes"][record["items"][0]["id"]] == "交班人请跟进，接班人已知悉。"
    assert "交班人请跟进，接班人已知悉。" not in record["notice"]
    assert record["confirmed_at"] and record["deadline"] is None
    record = action(client, record, "/deliveries/notice")
    assert record["deliveries"]["notice"]["status"] == "success"


def test_unknown_check_ids_do_not_count_and_confirmation_requires_all_items(client):
    record = submit(client, create(client))
    action(client, record, "/checks", {"item_id": "fake", "checked": True}, method="PATCH", status=422)
    action(client, record, "/confirm", status=422)
    record = check_remaining(client, record)
    record = action(client, record, "/confirm")
    assert record["phase"] == "CONFIRMED"


def test_push_failures_retry_same_content_without_resending_image(client):
    record = start(client, create(client))
    action(client, record, "/deliveries/notice", status=409)
    record = action(client, record, "/deliveries/brief", {"image": PNG})
    action(client, record, "/deliveries/notice", {"failure_mode": "notice-failed"}, status=502)
    record = get(client, record)
    assert record["phase"] == "READY"
    assert record["deliveries"]["notice"]["status"] == "failed"
    task = record["deliveries"]["notice"]["task_id"]
    record = action(client, record, "/deliveries/notice")
    assert record["phase"] == "PENDING_CONFIRM"
    assert record["deliveries"]["notice"]["task_id"] == task
    assert record["deliveries"]["notice"]["attempts"] == 2
    assert record["deliveries"]["brief"]["attempts"] == 1
    receipt = record["deliveries"]["notice"]["receipt"]
    record = action(client, record, "/deliveries/notice")
    assert record["deliveries"]["notice"]["receipt"] == receipt
    assert record["deliveries"]["notice"]["attempts"] == 2


def test_image_validation_and_stored_retry(client):
    record = start(client, create(client))
    action(client, record, "/deliveries/brief", {"image": "data:image/png;base64,invalid"}, status=422)
    action(client, record, "/deliveries/brief", {"image": PNG, "failure_mode": "brief-failed"}, status=502)
    record = get(client, record)
    record = action(client, record, "/deliveries/brief")
    response = client.get(f"/api/handovers/{record['id']}/image")
    assert response.status_code == 200 and response.content.startswith(b"\x89PNG")
    action(client, record, "/deliveries/brief", {"image": PNG + "different"}, status=409)


def test_rejection_rounds_have_separate_image_and_notice_tasks(client):
    record = create(client)
    for round_number in range(1, 4):
        record = submit(client, record)
        assert record["round"] == round_number
        record = historical_rejection(client, record, "补充详细处理经过" * 40)
        assert "补充详细处理经过" * 40 in record["notice"]
        record = action(client, record, "/deliveries/notice")
    history = record["delivery_history"]
    assert len([item for item in history if item["kind"] == "brief"]) == 3
    notices = [item for item in history if item["kind"] == "notice"]
    assert len(notices) == len({item["task_id"] for item in notices}) == 6
    assert record["revision"] == 2


def test_recollection_keeps_old_versions_and_clears_old_checks(client):
    record = submit(client, create(client))
    record = check_remaining(client, record)
    record = action(client, record, "/recollect", {"scenario": "sample"})
    assert record["phase"] == "DRAFT" and record["revision"] == 3
    assert record["checks"] == {} and record["notes"] == {}
    assert record["deliveries"] == {"brief": None, "notice": None}
    assert len(record["delivery_history"]) == 2
    old = client.get(f"/api/handovers/{record['id']}/versions/1").json()
    assert old["scenario"] == "empty"


def test_database_restart_restores_progress_and_delivery_receipts(settings):
    with TestClient(create_app(settings)) as first:
        record = submit(first, create(first))
        record = action(first, record, "/checks", {"item_id": record["items"][0]["id"], "checked": True, "note": "已核实"}, method="PATCH")
    with TestClient(create_app(settings)) as second:
        restored = get(second, record)
        assert restored["checks"] == record["checks"] and restored["notes"] == record["notes"]
        assert restored["deadline"] == record["deadline"]
        restored = action(second, restored, "/deliveries/notice")
        assert restored["deliveries"]["notice"]["receipt"] == record["deliveries"]["notice"]["receipt"]
        assert restored["deliveries"]["notice"]["attempts"] == 1


def test_unknown_delivery_result_is_never_retried_automatically(settings):
    class UncertainMessenger(SimulatedMessenger):
        calls = 0
        def send_text(self, text, **kwargs):
            self.calls += 1
            raise TimeoutError("sensitive upstream response must not leak")
    messenger = UncertainMessenger()
    with TestClient(create_app(settings, messenger=messenger)) as client:
        record = start(client, create(client))
        record = action(client, record, "/deliveries/brief", {"image": PNG})
        error = action(client, record, "/deliveries/notice", status=502)
        assert "sensitive" not in json.dumps(error)
        record = get(client, record)
        assert record["deliveries"]["notice"]["status"] == "unknown"
        action(client, record, "/deliveries/notice", status=409)
        assert messenger.calls == 1


def test_unconfigured_wecom_does_not_fall_back_to_simulated_success(tmp_path):
    with TestClient(production_app(Settings(database=tmp_path / "ops.sqlite3", runtime_mode="production", robot_group_id="100000000000000019", environment="test"))) as client:
        record = start(client, create(client, scenario="sample"))
        action(client, record, "/deliveries/brief", {"image": PNG}, status=502)
        assert get(client, record)["deliveries"]["brief"]["status"] == "failed"


def test_api_rejects_forged_phase_or_revision_and_exposes_no_files(client):
    record = create(client)
    response = client.patch("/api/handovers/" + record["id"], json={"expected_version": 1, "phase": "CONFIRMED"})
    assert response.status_code == 422
    for path in ("/api/handovers/missing", "/backend/app/config.py", "/.runtime/ops.sqlite3"):
        assert client.get(path).status_code == 404


def test_confirmed_round_keeps_checks_and_notes_after_recollection_and_restart(settings):
    with TestClient(create_app(settings)) as client:
        record = submit(client, create(client))
        record = check_remaining(client, record)
        item_id = record["items"][0]["id"]
        record = action(client, record, "/checks", {"item_id": item_id, "note": "已核实，下一班继续跟进"}, method="PATCH")
        confirmed = action(client, record, "/confirm")
        archive = confirmed["round_history"][0]
        assert archive["phase"] == "CONFIRMED_WITH_NOTE"
        assert archive["archive_reason"] == "confirmed"
        assert archive["checks"] == confirmed["checks"]
        assert archive["notes"] == confirmed["notes"]
        assert archive["confirmed_at"] == confirmed["confirmed_at"]
        record = action(client, confirmed, "/recollect", {"scenario": "sample"})
        assert record["checks"] == {} and record["notes"] == {}
        assert record["round_history"] == [archive]
    with TestClient(create_app(settings)) as restarted:
        restored = get(restarted, record)
        assert restored["round_history"] == [archive]
        assert archive["revision"] == confirmed["revision"] and restored["revision"] == archive["revision"] + 1
        assert archive["items"] == confirmed["items"]
        assert archive["people"] == confirmed["people"]


def test_rejected_round_archive_is_immutable_after_editing_and_resubmitting(client):
    record = submit(client, create(client))
    item_id = record["items"][0]["id"]
    record = action(client, record, "/checks", {"item_id": item_id, "checked": True, "note": "第一轮待补充处理记录"}, method="PATCH")
    record = historical_rejection(client, record, "缺少处理记录")
    first = record["round_history"][0]
    assert first["archive_reason"] == "rejected" and first["phase"] == "REJECTED"
    assert first["notes"][item_id] == "第一轮待补充处理记录"
    record = action(client, record, "", {"manuals": [manual("补充处理记录")]}, method="PATCH")
    assert record["round_history"] == [first]
    record = submit(client, record)
    record = action(client, record, "/checks", {"item_id": item_id, "note": "第二轮仍需核实"}, method="PATCH")
    record = historical_rejection(client, record, "再次核实")
    second, original = record["round_history"]
    assert original == first
    assert second["round"] == 2 and second["revision"] == first["revision"] + 1
    assert second["notes"][item_id] == "第二轮仍需核实"
    assert second["rejection"]["reason"] == "再次核实"
    assert first["manuals"] == [] and len(second["manuals"]) == 1


def test_recollection_archives_unfinished_round_without_overwriting_it(client):
    record = submit(client, create(client))
    item_id = record["items"][0]["id"]
    pending = action(client, record, "/checks", {"item_id": item_id, "checked": True, "note": "已核实一项"}, method="PATCH")
    record = action(client, pending, "/recollect")
    archive = record["round_history"][0]
    assert archive["round"] == 1 and archive["phase"] == "PENDING_CONFIRM"
    assert archive["archive_reason"] == "recollected"
    assert archive["checks"] == pending["checks"] and archive["notes"] == pending["notes"]
    assert archive["deadline"] == pending["deadline"]
    record = action(client, record, "/recollect")
    assert record["round_history"] == [archive]
