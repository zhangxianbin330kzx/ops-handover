import json
from pathlib import Path

import pytest

from backend.app.reason_validation import reason_error
from backend.tests.test_exception_handover import anomalies
from backend.tests.test_handover_api import PNG, action, client, create, explain, get, settings, start


CASES = json.loads((Path(__file__).parent / "fixtures" / "reason_validation.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("case", CASES)
def test_explicit_filler_and_placeholder_rule(case):
    assert bool(reason_error(case["text"])) is not case["valid"]


def seed_reason(client, record, value, phase=None):
    service = client.app.extensions["handover_service"]
    with service.store.connection(write=True) as connection:
        saved = service.store.get(connection, record["id"])
        saved["exception_reasons"][record["exception_items"][0]["id"]] = value
        if phase:
            saved["phase"] = phase
            if phase == "REJECTED":
                saved["rejection"] = {"category": "信息不完整", "reason": "历史退回"}
        service.store.save(connection, saved, "Seed pre-validation reason")
        # Recreate text already present before validation existed, including its stored version.
        snapshot = json.loads(connection.execute("SELECT body FROM snapshots WHERE handover_id=? AND revision=?",
                                                (saved["id"], saved["revision"])).fetchone()[0])
        snapshot["exception_reasons"] = saved["exception_reasons"]
        connection.execute("UPDATE snapshots SET body=? WHERE handover_id=? AND revision=?",
                           (json.dumps(snapshot), saved["id"], saved["revision"]))
    return get(client, record)


def test_invalid_reason_patch_is_atomic_and_clearing_still_saves(client, anomalies):
    record = create(client, scenario="sample")
    first, second = [item["id"] for item in record["exception_items"][:2]]
    failure = action(client, record, "", {"exception_reasons": {first: "磁满", second: "已处理。"}}, method="PATCH", status=422)
    assert failure["error"]["code"] == "INVALID_EXCEPTION_REASON"
    assert "具体原因" in failure["error"]["message"]
    unchanged = get(client, record)
    assert unchanged["version"] == record["version"] and unchanged["revision"] == record["revision"]
    assert unchanged["exception_reasons"] == {}
    saved = action(client, record, "", {"exception_reasons": {first: "磁满"}}, method="PATCH")
    cleared = action(client, saved, "", {"exception_reasons": {first: "  "}}, method="PATCH")
    assert first not in cleared["exception_reasons"]
    assert action(client, cleared, "/submit", status=422)["error"]["code"] == "EXCEPTION_REASONS_REQUIRED"


@pytest.mark.parametrize("phase", ["DRAFT", "REJECTED"])
def test_old_draft_reason_is_not_rechecked_on_unrelated_patch_but_blocks_new_submission(client, anomalies, phase):
    record = seed_reason(client, explain(client, create(client, scenario="sample")), "已检查", phase)
    saved = action(client, record, "", {"advice_state": "ignore"}, method="PATCH")
    assert saved["exception_reasons"] == record["exception_reasons"]
    failure = action(client, saved, "/submit", status=422)
    assert failure["error"]["code"] == "INVALID_EXCEPTION_REASON"
    assert get(client, saved)["phase"] == phase


def test_old_ready_reason_does_not_block_submission_or_first_delivery_or_history(client, anomalies):
    ready = seed_reason(client, start(client, create(client, scenario="sample")), "已处理")
    resumed = action(client, ready, "/submit")
    image = action(client, resumed, "/deliveries/brief", {"image": PNG})
    pending = action(client, image, "/deliveries/notice")
    assert pending["phase"] == "PENDING_CONFIRM"
    history = client.get("/api/handovers/{}/versions/{}".format(ready["id"], ready["revision"])).json()
    assert history["exception_reasons"] == ready["exception_reasons"]
