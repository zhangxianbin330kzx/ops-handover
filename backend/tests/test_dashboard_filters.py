"""V5.3 dashboard links must resolve to the same records as their counters."""
import pytest
from backend.tests.test_handover_api import client, create, settings  # noqa: F401


@pytest.mark.parametrize("shift", ["morning", "evening"])
def test_unfinished_and_risk_match_board_totals(client, shift):
    rec = create(client, handover=shift, scenario="sample", day="2026-12-14")
    base = "/api/handovers/{}/items?revision={}&group=changes".format(rec["id"], rec["revision"])
    board = rec["change_board"]
    all_rows = client.get(base).json()["items"]
    unfinished = client.get(base + "&execution_bucket=unfinished").json()
    assert unfinished["total"] == board["totals"]["unfinished_count"]
    assert {r["id"] for r in unfinished["items"]} == {
        r["id"] for r in all_rows if r["raw"]["progress_stage"] != "completed"
    }
    risk = client.get(base + "&execution_bucket=risk_blocked").json()
    assert risk["total"] == board["buckets"]["risk_blocked"]
    assert all(r["raw"]["execution_bucket"] == "risk_blocked" for r in risk["items"])
    pay = client.get(base + "&execution_bucket=unfinished&core_system=PAY").json()
    assert pay["total"] == next(row["unfinished_count"] for row in board["core_systems"] if row["system"] == "PAY")


def test_empty_acknowledgement_is_not_unfinished_work(client):
    rec = create(client, handover="evening", scenario="empty")
    query = "/api/handovers/{}/items?revision={}&group=changes&execution_bucket=unfinished"
    assert client.get(query.format(rec["id"], rec["revision"])).json()["total"] == 0
