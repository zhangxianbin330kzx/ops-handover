"""Explicit, versioned acknowledgement of incomplete business-source collection."""
import pytest

from backend.app.config import Settings
from backend.app.errors import IntegrationNoData, IntegrationNotConfigured, IntegrationUnavailable
from backend.app.integrations.messaging import SimulatedMessenger
from backend.app.main import create_app
from backend.tests.client import TestClient
from backend.tests.test_handover_api import PNG, action, check_remaining, create, explain, get, submit


NOTES = {
    "inspection": "巡检接口超时，已登记本班核查范围，接班后继续补查未返回的检查项。",
    "alerts": "告警接口连接超时，已登记待补查范围，接班人继续核实告警清单。",
    "changes": "变更接口维护中，已记录本班执行窗口，恢复后继续核对变更清单。",
    "todos": "待办接口连接超时，已保存人工跟进记录，接班后补查完整任务清单。",
}


class GapCollector:
    source = "sample"

    def __init__(self):
        self.failures = {"alerts": IntegrationUnavailable}
        self.rows = {}

    def collect(self, key, day, handover, scenario):
        if key in self.failures:
            raise self.failures[key]("Synthetic source unavailable")
        return self.rows.get(key, [])


class RecordingMessenger(SimulatedMessenger):
    def __init__(self):
        self.texts = []

    def send_text(self, text, **kwargs):
        self.texts.append(text)
        return super().send_text(text, **kwargs)


@pytest.fixture
def context(tmp_path):
    collector, sender = GapCollector(), RecordingMessenger()
    app = create_app(Settings(database=tmp_path / "gaps.sqlite3", environment="test"),
                     collector=collector, messenger=sender)
    with TestClient(app) as client:
        yield client, collector, sender


def explain_gaps(client, record, notes):
    return action(client, record, "", {"collection_exceptions": notes}, method="PATCH")


def test_failed_collection_still_blocks_by_default_including_direct_push(context):
    client, _, sender = context
    record = create(client, scenario="sample")
    assert record["collection_exceptions"] == {} and record["collection_gaps"] == []
    for path, fields in (("/submit", {}), ("/deliveries/brief", {"image": PNG}), ("/deliveries/notice", {})):
        failure = action(client, record, path, fields, status=422)
        assert failure["error"]["code"] == "COLLECTION_FAILED"
    assert get(client, record)["version"] == record["version"]
    assert sender.texts == []


@pytest.mark.parametrize("key", ["inspection", "alerts", "changes", "todos"])
def test_each_core_business_source_can_be_handed_over_with_explicit_note(context, key):
    client, collector, _ = context
    collector.failures = {key: IntegrationUnavailable}
    record = explain_gaps(client, create(client, handover="evening", scenario="sample"), {key: NOTES[key]})
    assert [gap["key"] for gap in record["collection_gaps"]] == [key]
    pending = submit(client, record)
    assert pending["phase"] == "PENDING_CONFIRM"
    assert next(item["status"] for item in pending["snapshot"]["requests"] if item["key"] == key) == "error"


def test_valid_empty_business_results_remain_normal_without_gap_notes(context):
    client, collector, _ = context
    collector.failures = {}
    pending = submit(client, create(client, scenario="sample"))
    assert pending["collection_exceptions"] == {} and pending["collection_gaps"] == []
    assert not any(item.get("collection_gap") for item in pending["items"])
    assert next(item["id"] for item in pending["items"] if item["key"] == "alerts") == "alerts-empty"


def test_each_failed_source_requires_its_own_note_and_statuses_are_preserved(context):
    client, collector, _ = context
    collector.failures = {"alerts": IntegrationNoData, "todos": IntegrationNotConfigured}
    record = create(client, scenario="sample")
    original_requests = record["snapshot"]["requests"]
    record = explain_gaps(client, record, {"alerts": NOTES["alerts"]})
    failure = action(client, record, "/submit", status=422)
    assert failure["error"]["code"] == "COLLECTION_FAILED" and "待办" in failure["error"]["message"]
    record = explain_gaps(client, record, {"todos": NOTES["todos"]})
    assert record["collection_exceptions"] == {key: NOTES[key] for key in ("alerts", "todos")}
    assert record["snapshot"]["requests"] == original_requests
    for key in ("alerts", "todos"):
        assert [item["id"] for item in record["items"] if item["key"] == key] == ["collection-gap-" + key]
    summary = client.get("/api/handovers/" + record["id"] + "/summary").json()
    assert summary["collection_exceptions"] == record["collection_exceptions"]
    assert summary["summary"]["groups"]["alerts"]["record_total"] == 0
    assert summary["summary"]["groups"]["alerts"]["request_status"] == "no_data"
    pending = submit(client, record)
    assert pending["phase"] == "PENDING_CONFIRM"
    assert pending["snapshot"]["requests"] == original_requests


def test_gap_acknowledgement_is_single_explicit_check_and_cannot_use_bulk(context):
    client, _, _ = context
    record = explain_gaps(client, create(client, scenario="sample"), {"alerts": NOTES["alerts"]})
    pending = check_remaining(client, submit(client, record), skip=("alerts",))
    gap_id = "collection-gap-alerts"
    assert action(client, pending, "/confirm", status=422)["error"]["code"] == "INCOMPLETE_CHECKS"
    for group in ("all", "alerts"):
        failure = action(client, pending, "/checks/bulk", {"group": group, "item_ids": [gap_id], "checked": True}, status=422)
        assert failure["error"]["code"] == "INDIVIDUAL_CHECK_REQUIRED"
    failure = action(client, pending, "/checks/bulk", {"group": "alerts", "module_count": 1, "checked": True}, status=422)
    assert failure["error"]["code"] == "INDIVIDUAL_CHECK_REQUIRED"
    action(client, pending, "/checks", {"item_id": "alerts-empty", "checked": True}, method="PATCH", status=422)
    pending = action(client, pending, "/checks", {"item_id": gap_id, "note": "接班后先补查告警清单"}, method="PATCH")
    assert action(client, pending, "/confirm", status=422)["error"]["code"] == "INCOMPLETE_CHECKS"
    pending = action(client, pending, "/checks", {"item_id": gap_id, "checked": True}, method="PATCH")
    confirmed = action(client, pending, "/confirm")
    assert confirmed["phase"] == "CONFIRMED_WITH_NOTE"
    assert confirmed["round_history"][0]["checks"][gap_id] is True
    assert confirmed["collection_exceptions"] == record["collection_exceptions"]


def test_generated_and_customized_notice_keep_gap_name_and_note_when_pushed(context):
    client, _, sender = context
    record = explain(client, explain_gaps(client, create(client, scenario="sample"), {"alerts": NOTES["alerts"]}))
    assert NOTES["alerts"] in record["notice_generated"] and "告警大屏监控" in record["notice_generated"]
    customized = "交班人补充：请优先跟进本班未完成事项。"
    response = client.put("/api/handovers/" + record["id"] + "/notice", json={
        "expected_version": record["version"], "context": record["notice_context"], "content": customized})
    assert response.status_code == 200, response.text
    record = response.json()
    assert customized in record["notice"] and NOTES["alerts"] in record["notice"]
    assert record["notice"].count("【带缺项交接 · 待核实】") == 1
    pending = submit(client, record)
    assert sender.texts == [pending["notice"]]
    assert customized in sender.texts[0] and NOTES["alerts"] in sender.texts[0]
    snapshot = client.get("/api/handovers/{}/versions/{}".format(pending["id"], pending["revision"])).json()
    assert snapshot["collection_exceptions"] == pending["collection_exceptions"]
    assert snapshot["collection_gaps"][0]["note"] == NOTES["alerts"]


@pytest.mark.parametrize("layout", ["moved", "duplicated", "heading_removed"])
def test_editing_a_generated_notice_sends_one_current_gap_block(context, layout):
    client, collector, sender = context
    keys = ("inspection", "alerts")
    collector.failures = {key: IntegrationUnavailable for key in keys}
    record = explain(client, explain_gaps(client, create(client, scenario="sample"),
                                          {key: NOTES[key] for key in keys}))
    block, body = record["notice"].split("\n\n", 1)
    old = block.replace(NOTES["inspection"], "原说明中的错误进展")
    if layout == "duplicated":
        old = block + "\n\n" + old
    elif layout == "heading_removed":
        old = old.split("\n", 1)[1]
    intro = "请优先跟进下面记录。"
    custom = (intro + "\n\n" + old + "\n\n" + body).replace("\n", "\r\n")
    response = client.put("/api/handovers/" + record["id"] + "/notice", json={
        "expected_version": record["version"], "context": record["notice_context"], "content": custom})
    assert response.status_code == 200
    saved = response.json()
    expected = block + "\n\n" + intro + "\r\n\r\n" + body.replace("\n", "\r\n")
    assert saved["notice"] == expected
    pending = submit(client, saved)
    assert sender.texts == [expected] and pending["notice"] == expected


def test_notes_are_versioned_merge_independently_clear_and_reset_on_recollection(context):
    client, collector, _ = context
    collector.failures["todos"] = IntegrationUnavailable
    original = create(client, scenario="sample")
    saved = explain_gaps(client, original, {"alerts": NOTES["alerts"]})
    assert saved["revision"] == original["revision"] + 1
    assert saved["version"] == original["version"] + 1
    assert explain_gaps(client, saved, {"alerts": NOTES["alerts"]})["version"] == saved["version"]
    assert action(client, original, "", {"collection_exceptions": {"todos": NOTES["todos"]}}, method="PATCH", status=409)["error"]["code"] == "STALE_VERSION"
    merged = explain_gaps(client, saved, {"todos": NOTES["todos"]})
    cleared = explain_gaps(client, merged, {"alerts": "  "})
    assert cleared["collection_exceptions"] == {"todos": NOTES["todos"]}
    assert action(client, cleared, "/submit", status=422)["error"]["code"] == "COLLECTION_FAILED"
    pending = submit(client, explain_gaps(client, cleared, {"alerts": NOTES["alerts"]}))
    old_revision = pending["revision"]
    refreshed = action(client, pending, "/recollect")
    assert refreshed["collection_exceptions"] == {} and refreshed["collection_gaps"] == []
    assert refreshed["checks"] == {} and refreshed["phase"] == "DRAFT"
    assert refreshed["round_history"][0]["collection_exceptions"] == pending["collection_exceptions"]
    old = client.get("/api/handovers/{}/versions/{}".format(pending["id"], old_revision)).json()
    assert old["collection_exceptions"] == pending["collection_exceptions"]
    assert action(client, refreshed, "/submit", status=422)["error"]["code"] == "COLLECTION_FAILED"


@pytest.mark.parametrize("key", ["duty", "online", "batch", "alert_events", "maintenance", "fake", "inspection", "changes"])
def test_only_current_failed_core_business_keys_accept_notes(context, key):
    client, _, _ = context
    record = create(client, scenario="sample")
    failure = action(client, record, "", {"collection_exceptions": {key: NOTES["alerts"]}}, method="PATCH", status=422)
    assert failure["error"]["code"] == "INVALID_COLLECTION_EXCEPTION"
    assert get(client, record)["version"] == record["version"]


@pytest.mark.parametrize("note", ["已处理。", "待查", "【请填写：接口情况】", "。。。", 1, None, [], {}, "字" * 2001])
def test_invalid_notes_rejected_atomically(context, note):
    client, collector, _ = context
    collector.failures["todos"] = IntegrationUnavailable
    record = create(client, scenario="sample")
    action(client, record, "", {"collection_exceptions": {"alerts": NOTES["alerts"], "todos": note}}, method="PATCH", status=422)
    unchanged = get(client, record)
    assert unchanged["version"] == record["version"] and unchanged["collection_exceptions"] == {}


def test_duty_remains_a_hard_requirement_even_with_all_business_gap_notes(context):
    client, _, _ = context
    class FailedDuty:
        source = "sample"

        def roster(self, *args):
            raise IntegrationUnavailable("Synthetic roster unavailable")

    client.app.extensions["handover_service"].duty_provider = FailedDuty()
    record = explain_gaps(client, create(client, scenario="sample"), {"alerts": NOTES["alerts"]})
    for path, fields in (("/submit", {}), ("/deliveries/brief", {"image": PNG})):
        failure = action(client, record, path, fields, status=422)
        assert failure["error"]["code"] == "COLLECTION_FAILED" and "值班人员" in failure["error"]["message"]


def test_legacy_missing_map_has_no_implicit_permission_to_handover(context):
    client, _, _ = context
    record = create(client, scenario="sample")
    service = client.app.extensions["handover_service"]
    with service.store.connection(write=True) as connection:
        old = service.store.get(connection, record["id"])
        old.pop("collection_exceptions")
        old["checks"]["alerts-empty"] = True
        service.store.save(connection, old)
    legacy = get(client, record)
    assert legacy["collection_exceptions"] == {} and legacy["collection_gaps"] == []
    assert action(client, legacy, "/submit", status=422)["error"]["code"] == "COLLECTION_FAILED"


def test_whole_module_check_is_atomic_across_pages_and_rechecks_scope(context):
    client, collector, _ = context
    collector.failures = {}
    collector.rows["alerts"] = [{"alertKey": "LOCAL-{}".format(i), "status": "已关闭"} for i in range(125)]
    pending = submit(client, create(client, scenario="sample"))
    alerts = [item for item in pending["items"] if item["key"] == "alerts"]
    pending = action(client, pending, "/checks", {"item_id": alerts[0]["id"], "checked": True, "note": "已阅读详细记录"}, method="PATCH")
    failure = action(client, pending, "/checks/bulk", {"group": "alerts", "checked": True, "module_count": 125}, status=409)
    assert failure["error"]["code"] == "STALE_CHECK_SCOPE"
    unchanged = get(client, pending)
    assert unchanged["checks"] == pending["checks"] and unchanged["version"] == pending["version"]
    compact = action(client, pending, "/checks/bulk?compact=true", {"group": "alerts", "checked": True, "module_count": 124})
    assert compact["progress"]["groups"]["alerts"] == {"total": 125, "checked": 125}
    saved = get(client, compact)
    assert all(saved["checks"][item["id"]] is True for item in alerts)
    assert saved["notes"][alerts[0]["id"]] == "已阅读详细记录"
    assert action(client, saved, "/confirm", status=422)["error"]["code"] == "INCOMPLETE_CHECKS"
