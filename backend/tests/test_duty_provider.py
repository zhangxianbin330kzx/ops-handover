from datetime import date, datetime
from unittest.mock import Mock

import pytest

from backend.app.errors import IntegrationUnavailable
from backend.app.integrations.duty import A_POST, DISPATCH_POST, CST, ScheduleDutyProvider, handover_duty, member_key, validate_roster


def provider(payload):
    response = Mock()
    response.json.return_value = payload
    session = Mock()
    session.get.return_value = response
    return ScheduleDutyProvider(lambda: "test-only-secret", session,
                                url="https://schedule.invalid/schedule-v2/query-team-schedule-by-date"), session


def test_schedule_request_uses_supplied_contract_and_beijing_noon():
    duty, session = provider({"data": {"m": [{"teamSchedule": [{"teamName": DISPATCH_POST, "userName": "调度", "userAccount": "dispatch"}]}], "n": []}})
    result = duty.roster(date(2026, 10, 29))
    args, kwargs = session.get.call_args
    assert args[0].endswith("/schedule-v2/query-team-schedule-by-date")
    assert kwargs["params"] == {"dutyDate": int(datetime(2026, 10, 29, 12, tzinfo=CST).timestamp() * 1000)}
    assert kwargs["cookies"] == {"TGC": "test-only-secret"}
    assert kwargs["timeout"] == 10
    assert result["day_shift"][0]["userAccount"] == "dispatch"
    assert result["night_shift"] == []


@pytest.mark.parametrize("payload", [{}, {"data": {"m": [], "n": None}}, {"data": {"m": [{}], "n": []}}])
def test_malformed_schedule_is_not_empty_success(payload):
    duty, _ = provider(payload)
    with pytest.raises(IntegrationUnavailable):
        duty.roster(date(2026, 10, 29))


def test_upstream_exception_does_not_expose_credentials():
    duty, session = provider({})
    session.get.side_effect = RuntimeError("test-only-secret")
    with pytest.raises(IntegrationUnavailable) as failure:
        duty.roster(date(2026, 10, 29))
    assert "test-only-secret" not in str(failure.value)


def test_morning_fetches_previous_date_and_evening_fetches_once():
    class Roster:
        def __init__(self): self.queries = []
        def roster(self, day, handover_date, scenario):
            self.queries.append(day)
            return {shift: [{"teamName": A_POST, "userName": str(day) + shift}] for shift in ("day_shift", "night_shift")}
    source = Roster()
    result = handover_duty(source, "morning", date(2026, 1, 1))
    assert source.queries == [date(2025, 12, 31), date(2026, 1, 1)]
    assert result["outgoing"]["person"]["userName"] == "2025-12-31night_shift"
    source.queries.clear()
    handover_duty(source, "evening", date(2026, 1, 1))
    assert source.queries == [date(2026, 1, 1)]


@pytest.mark.parametrize("field", ["teamName", "userName", "userAccount", "mobilePhone"])
@pytest.mark.parametrize("value", [123, [], {}, True])
def test_roster_rejects_non_string_identity_and_display_fields(field, value):
    person = {"teamName": A_POST, "userName": "值班人员", field: value}
    with pytest.raises(IntegrationUnavailable):
        validate_roster({"day_shift": [person], "night_shift": []})


def test_roster_retains_name_fallback_and_optional_phone():
    person = {"teamName": A_POST, "userName": "值班人员", "userAccount": None, "mobilePhone": None}
    assert validate_roster({"day_shift": [person], "night_shift": []})["day_shift"] == [person]
    assert member_key(person) == A_POST + "|值班人员"


def test_current_with_invalid_duty_stays_readable_and_recollection_recovers(tmp_path):
    from backend.app.config import Settings
    from backend.app.main import create_app
    from backend.tests.client import TestClient
    from backend.tests.test_handover_api import action
    from backend.tests.test_people_gate import Duty, EmptyCollector

    class InvalidDuty(Duty):
        valid = False

        def roster(self, day, handover_date, scenario):
            result = super().roster(day, handover_date, scenario)
            if not self.valid:
                result["day_shift"][0]["userAccount"] = 123
            return result

    duty = InvalidDuty()
    app = create_app(Settings(database=tmp_path / "invalid-duty.sqlite3"),
                     collector=EmptyCollector(), duty_provider=duty)
    with TestClient(app) as client:
        first = client.post("/api/handovers/current", json={"handover": "morning"})
        assert first.status_code == 200
        record = first.json()
        assert next(row for row in record["snapshot"]["requests"] if row["key"] == "duty")["status"] == "error"
        assert record["snapshot"]["duty"] is None
        assert all(person["kind"] == "error" for person in record["people"].values())
        again = client.post("/api/handovers/current", json={"handover": "morning"})
        assert again.status_code == 200 and again.json()["id"] == record["id"]
        assert action(client, record, "/submit", status=422)["error"]["code"] == "COLLECTION_FAILED"
        duty.valid = True
        recovered = action(client, record, "/recollect")
        assert recovered["revision"] == record["revision"] + 1
        assert all(person["kind"] == "ok" for person in recovered["people"].values())
