from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime
from uuid import uuid4

import pytest
from backend.tests.client import TestClient

from backend.app.config import Settings
from backend.app.main import create_app
from backend.tests.test_handover_api import action, create, get, submit


@pytest.mark.parametrize("environment,enabled", [("production", False), ("development", False), ("test", True)])
def test_environment_exposes_an_explicit_test_tools_switch(tmp_path, monkeypatch, environment, enabled):
    monkeypatch.setenv("OPS_MODE", "demo")
    monkeypatch.setenv("OPS_ENV", environment)
    settings = Settings.from_env()
    assert settings.environment == environment
    assert settings.test_tools_enabled is enabled
    with TestClient(create_app(Settings(database=tmp_path / "ops.sqlite3", environment=environment))) as client:
        options = client.get("/api/options").json()
        assert options["environment"] == environment
        assert options["test_tools_enabled"] is enabled


def test_environment_defaults_to_production(monkeypatch):
    monkeypatch.delenv("OPS_ENV", raising=False)
    assert Settings.from_env().environment == "production"
    assert Settings().test_tools_enabled is False


@pytest.mark.parametrize("instant,day,direction", [
    ("2026-10-29T06:59:00+00:00", "2026-10-29", "morning"),
    ("2026-10-29T07:00:00+00:00", "2026-10-29", "evening"),
    ("2026-10-29T16:00:00+00:00", "2026-10-30", "morning"),
])
def test_current_uses_server_beijing_date_and_fifteen_oclock_boundary(tmp_path, monkeypatch, instant, day, direction):
    class Clock:
        @staticmethod
        def now(tz):
            return datetime.fromisoformat(instant).astimezone(tz)

    monkeypatch.setattr("backend.app.main.datetime", Clock)
    with TestClient(create_app(Settings(database=tmp_path / "ops.sqlite3"))) as client:
        response = client.post("/api/handovers/current")
        assert response.status_code == 200, response.text
        record = response.json()
        assert (record["handover_date"], record["handover"]) == (day, direction)
        assert record["is_current"] is True
        assert record["scenario"] == "sample"
        assert "summary" in record and "items" not in record
        assert "raw" not in record["snapshot"]
        assert client.get("/api/options").json()["today"] == day
        explicit = client.post("/api/handovers/current", json={"handover": "evening"}).json()
        assert explicit["handover_date"] == day and explicit["handover"] == "evening"
        assert client.post("/api/handovers/current", json={"handover_date": "2000-01-01"}).status_code == 422


def test_current_does_not_adopt_manual_or_demo_records_and_survives_restart(tmp_path):
    settings = Settings(database=tmp_path / "ops.sqlite3", environment="test")
    with TestClient(create_app(settings)) as client:
        today = client.get("/api/options").json()["today"]
        earlier = create(client, scenario="sample", day=today)
        demo = create(client, scenario="demo30", day=today)
        current = client.post("/api/handovers/current", json={"handover": "morning"}).json()
        again = client.post("/api/handovers/current", json={"handover": "morning"}).json()
        assert current["id"] not in (earlier["id"], demo["id"])
        assert current["id"] == again["id"]
        assert current["version"] == again["version"] == 1
        listed = client.get("/api/handovers").json()
        assert len(listed) == 3
        assert {item["id"]: item["is_current"] for item in listed} == {
            current["id"]: True, earlier["id"]: False, demo["id"]: False,
        }
    with TestClient(create_app(settings)) as client:
        reopened = client.post("/api/handovers/current", json={"handover": "morning"}).json()
        assert reopened["id"] == current["id"]
        assert len(client.get("/api/handovers").json()) == 3


def test_current_concurrent_opens_create_one_record_per_date_and_direction(tmp_path, monkeypatch):
    app = create_app(Settings(database=tmp_path / "ops.sqlite3"))
    with TestClient(app):
        service = app.extensions['handover_service']
        calls = []
        original = service.collect
        def count_collect(day, shift, scenario):
            calls.append((day, shift))
            return original(day, shift, scenario)
        monkeypatch.setattr(service, "collect", count_collect)
        with ThreadPoolExecutor(max_workers=6) as executor:
            records = list(executor.map(lambda _: service.open_current(date(2026, 10, 29), "morning"), range(6)))
        assert len({record["id"] for record in records}) == 1
        assert calls == [(date(2026, 10, 29), "morning")]
        assert len(service.list()) == 1
        assert len(records[0]["versions"]) == 1
        evening = service.open_current(date(2026, 10, 29), "evening")
        next_day = service.open_current(date(2026, 10, 30), "morning")
        assert len({records[0]["id"], evening["id"], next_day["id"]}) == 3


def test_completed_current_reopens_without_new_draft_or_reset(tmp_path):
    with TestClient(create_app(Settings(database=tmp_path / "ops.sqlite3"))) as client:
        record = client.post("/api/handovers/current", json={"handover": "morning"}).json()
        record = submit(client, record)
        for item in record["items"]:
            record = action(client, record, "/checks", {"item_id": item["id"], "checked": True}, method="PATCH")
        confirmed = action(client, record, "/confirm")
        reopened = client.post("/api/handovers/current", json={"handover": "morning"}).json()
        assert reopened["id"] == confirmed["id"]
        assert reopened["phase"] == "CONFIRMED"
        assert reopened["version"] == confirmed["version"]
        assert reopened["checks"] == confirmed["checks"]
        assert len(client.get("/api/handovers").json()) == 1


@pytest.mark.parametrize("submitted", [False, True])
def test_current_cannot_be_changed_to_a_test_scenario_even_in_test_environment(tmp_path, submitted):
    with TestClient(create_app(Settings(database=tmp_path / "ops.sqlite3", environment="test"))) as client:
        record = client.post("/api/handovers/current").json()
        if submitted:
            record = submit(client, record)
        error = action(client, record, "/recollect", {"scenario": "demo30"}, status=403)
        assert error["error"]["code"] == "CURRENT_SCENARIO_LOCKED"
        saved = get(client, record)
        assert saved["version"] == record["version"]
        assert saved["scenario"] == "sample"
        assert saved["phase"] == record["phase"]


@pytest.mark.parametrize("scenario", ["demo30", "empty", "partial", "failed"])
def test_production_rejects_test_create_and_recollect_without_modifying_records(tmp_path, scenario):
    with TestClient(create_app(Settings(database=tmp_path / "ops.sqlite3"))) as client:
        response = client.post("/api/handovers", json={"request_id": str(uuid4()), "handover": "morning", "scenario": scenario})
        assert response.status_code == 403
        assert response.json()["error"]["code"] == "TEST_TOOLS_DISABLED"
        assert client.get("/api/handovers").json() == []
        record = client.post("/api/handovers/current").json()
        error = action(client, record, "/recollect", {"scenario": scenario}, status=403)
        assert error["error"]["code"] == "TEST_TOOLS_DISABLED"
        assert get(client, record)["version"] == record["version"]


def test_production_rejects_failure_injection_without_creating_delivery(tmp_path):
    with TestClient(create_app(Settings(database=tmp_path / "ops.sqlite3"))) as client:
        record = client.post("/api/handovers/current").json()
        for mode in ("brief-failed", "notice-failed"):
            error = action(client, record, "/deliveries/notice", {"failure_mode": mode}, status=403)
            assert error["error"]["code"] == "TEST_TOOLS_DISABLED"
        assert get(client, record)["delivery_history"] == []


def test_existing_simulated_history_is_readable_but_not_mutable_in_production(tmp_path):
    database = tmp_path / "ops.sqlite3"
    with TestClient(create_app(Settings(database=database, environment="test"))) as client:
        record = create(client, scenario="demo30")
    with TestClient(create_app(Settings(database=database))) as client:
        assert get(client, record)["id"] == record["id"]
        for path in ("/recollect", "/submit", "/deliveries/notice"):
            error = action(client, record, path, status=403)
            assert error["error"]["code"] == "TEST_TOOLS_DISABLED"
        assert get(client, record)["version"] == record["version"]
