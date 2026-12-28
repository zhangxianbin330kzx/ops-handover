from copy import deepcopy
from datetime import date, datetime

import pytest

from backend.app.integrations.duty import CST
from backend.app.integrations.handover_info import filter_maintenance


DAY = date(2026, 11, 9)
AT = datetime(2026, 11, 9, 20, tzinfo=CST)


def module(rows):
    return {"status": "ok", "source": "upstream", "message": "已采集", "data": rows}


@pytest.mark.parametrize("start,end,kept", [
    ("2026-11-09 11:00:00", "2026-11-09 18:00:00", False),
    ("2026-11-09 11:00:00", "2026-11-09 20:00:00", False),
    ("2026-11-09 11:00:00", "2026-11-09 20:00:01", True),
    ("2026-11-09 20:00", "2026-11-09 23:00", True),
    ("2026-11-09 22:00:00", "2026-11-09 23:00:00", True),
    ("2026-11-10 11:00:00", "2026-11-10 18:00:00", False),
    ("2026-11-08 11:00:00", "2026-11-08 18:00:00", False),
    ("2026-11-08 23:00:00", "2026-11-09 21:00:00", True),
    ("2026-11-09 23:00:00", "2026-11-10 02:00:00", True),
    ("2026-11-10 00:00:00", "2026-11-10 02:00:00", False),
    ("2026-11-09T11:00:00+08:00", "2026-11-09T12:00:00Z", False),
    ("2026-11-09T15:00:00Z", "2026-11-09T18:00:00Z", True),
    ("2026-11-09T11:00:00.123", "2026-11-09T20:00:00.001000", True),
])
def test_maintenance_must_overlap_handover_day_and_not_have_ended(start, end, kept):
    row = {"informTitle": "维护窗口", "startTime": start, "endTime": end}
    original = module([row])
    before = deepcopy(original)
    result = filter_maintenance(original, DAY, "morning", AT)
    assert result["data"] == ([row] if kept else [])
    assert result["status"] == "ok" and result["source"] == "upstream"
    assert original == before


def test_previous_window_ending_at_midnight_does_not_belong_to_new_day():
    row = {"startTime": "2026-11-08 23:00:00", "endTime": "2026-11-09 00:00:00"}
    before_day = datetime(2026, 11, 8, 22, tzinfo=CST)
    assert filter_maintenance(module([row]), DAY, "morning", before_day)["data"] == []


@pytest.mark.parametrize("start,end,at,kept", [
    ("2026-11-10 00:00:00", "2026-11-10 02:00:00", "2026-11-09T20:00:00+08:00", True),
    ("2026-11-10 08:59:59", "2026-11-10 10:00:00", "2026-11-09T20:00:00+08:00", True),
    ("2026-11-10 09:00:00", "2026-11-10 10:00:00", "2026-11-09T20:00:00+08:00", False),
    ("2026-11-11 01:00:00", "2026-11-11 02:00:00", "2026-11-09T20:00:00+08:00", False),
    ("2026-11-10T00:59:59Z", "2026-11-10T02:00:00Z", "2026-11-09T20:00:00+08:00", True),
    ("2026-11-10T01:00:00Z", "2026-11-10T02:00:00Z", "2026-11-09T20:00:00+08:00", False),
    ("2026-11-10 01:00:00", "2026-11-10 03:00:00", "2026-11-10T02:00:00+08:00", True),
    ("2026-11-10 01:00:00", "2026-11-10 02:00:00", "2026-11-10T02:00:00+08:00", False),
])
def test_evening_window_extends_to_next_day_nine_without_retaining_ended_work(start, end, at, kept):
    row = {"startTime": start, "endTime": end}
    result = filter_maintenance(module([row]), DAY, "evening", datetime.fromisoformat(at))
    assert result["data"] == ([row] if kept else [])


def test_evening_window_crosses_year_boundary():
    rows = [{"startTime": "2027-01-01 08:00:00", "endTime": "2027-01-01 09:00:00"},
            {"startTime": "2027-01-01 09:00:00", "endTime": "2027-01-01 10:00:00"}]
    result = filter_maintenance(module(rows), date(2026, 12, 31), "evening",
                                datetime(2026, 12, 31, 20, tzinfo=CST))
    assert result["data"] == rows[:1]


@pytest.mark.parametrize("fields", [
    {}, {"startTime": None, "endTime": None},
    {"startTime": "", "endTime": "2026-11-09 18:00:00"},
    {"startTime": "2026-11-09 11:00:00", "endTime": ""},
    {"startTime": "11:00", "endTime": "18:00"},
    {"startTime": "2026-11-09", "endTime": "2026-11-09"},
    {"startTime": "2026-11-09 11:00:00", "endTime": "时间待核实"},
    {"startTime": "2026-11-09 11:00:00", "endTime": "2026-11-09 25:00:00"},
    {"startTime": "2026-02-30 11:00:00", "endTime": "2026-11-09 18:00:00"},
    {"startTime": "2026-11-09 19:00:00", "endTime": "2026-11-09 18:00:00"},
    {"startTime": "2026-11-09 18:00:00", "endTime": "2026-11-09 18:00:00"},
])
def test_uncertain_or_invalid_windows_are_retained(fields):
    row = {"informTitle": "需核实维护时间", **fields}
    assert filter_maintenance(module([row]), DAY, "morning", AT)["data"] == [row]


def test_filter_preserves_order_duplicates_and_unavailable_source_states():
    first = {"informTitle": "通告甲", "startTime": "2026-11-09 21:00", "endTime": "2026-11-09 22:00"}
    second = {"informTitle": "通告乙", "startTime": "2026-11-09 20:00", "endTime": "2026-11-09 23:00"}
    assert filter_maintenance(module([first, second, first]), DAY, "morning", AT)["data"] == [first, second, first]
    assert filter_maintenance(module([]), DAY, "morning", AT) == module([])
    for status in ("unconfigured", "error", "no_data"):
        value = {"status": status, "data": None, "message": "待核实"}
        assert filter_maintenance(value, DAY, "morning", AT) == value
    assert filter_maintenance(None, DAY, "morning", AT) is None
