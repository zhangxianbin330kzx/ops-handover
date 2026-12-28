from datetime import date, timedelta
import json
import sqlite3
from unittest.mock import Mock

import pytest
from backend.tests.client import TestClient

from backend import site_adapters, site_config
from backend.app.config import PROJECT, Settings
from backend.app.errors import DomainError, IntegrationNoData, IntegrationNotConfigured
from backend.app.integrations.collection import SiteCollector, build_collector, collect_snapshot
from backend.app.integrations.duty import ScheduleDutyProvider, SiteDutyProvider, build_duty_provider
from backend.app.integrations.messaging import SimulatedMessenger, WeComMessenger, build_messenger
from backend.app.main import create_app
from backend.app.store import Store
from backend.tests.test_handover_api import check_remaining, action, get, production_app, submit
from backend.tests.test_messaging import Session

DAY = date(2026, 10, 29)


def test_single_mode_switch_and_database_defaults(monkeypatch):
    for name in ("OPS_MODE", "OPS_DB_PATH"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(site_config, "RUN_MODE", "demo")
    assert Settings.from_env().database == PROJECT / ".runtime" / "ops.sqlite3"
    monkeypatch.setattr(site_config, "RUN_MODE", "production")
    settings = Settings.from_env()
    assert settings.runtime_mode == "production"
    assert settings.database == PROJECT / ".runtime" / "ops-production.sqlite3"
    monkeypatch.setenv("OPS_MODE", "demo")
    assert Settings.from_env().runtime_mode == "demo"
    monkeypatch.setenv("OPS_MODE", "invalid")
    with pytest.raises(ValueError, match="demo.*production"):
        Settings.from_env()


@pytest.mark.parametrize("mode,environment,expected", [
    ("demo", "test", True), ("demo", "production", False), ("production", "test", False),
])
def test_test_tools_require_demo_and_test(mode, environment, expected):
    assert Settings(runtime_mode=mode, environment=environment).test_tools_enabled is expected


def test_demo_ignores_old_live_mode_flags_without_calling_adapters_or_network(tmp_path, monkeypatch):
    for name, value in {"OPS_MODE": "demo", "OPS_DUTY_MODE": "upstream", "OPS_PUSH_MODE": "wecom",
                        "OPS_TGC_PROVIDER": "missing.module:get_secret", "OPS_ROBOT_RESPONSE_VERIFIER": "missing.module:verify",
                        "OPS_ROBOT_URL": "https://gateway.invalid/send", "OPS_DB_PATH": str(tmp_path / "demo.sqlite3")}.items():
        monkeypatch.setenv(name, value)
    never = Mock(side_effect=AssertionError("demo cannot access a live adapter"))
    monkeypatch.setattr(site_adapters, "get_duty", never)
    monkeypatch.setattr(site_adapters, "collect_inspection", never)
    monkeypatch.setattr("requests.Session.get", never)
    monkeypatch.setattr("requests.Session.post", never)
    settings = Settings.from_env()
    assert build_collector(settings).source == build_duty_provider(settings).source == "sample"
    assert isinstance(build_messenger(settings), SimulatedMessenger)
    with TestClient(create_app(settings)) as client:
        record = client.post("/api/handovers/current").json()
        assert record["runtime_mode"] == record["snapshot"]["runtime_mode"] == "demo"
        assert all(item["status"] == "ok" for item in record["snapshot"]["requests"])
        assert client.get("/api/health").json()["push_mode"] == "simulated"
    never.assert_not_called()


def test_production_ignores_old_sample_flags_and_never_falls_back(tmp_path):
    settings = Settings(runtime_mode="production", database=tmp_path / "production.sqlite3",
                        duty_mode="sample", push_mode="simulated", environment="test")
    assert isinstance(build_collector(settings), SiteCollector)
    assert isinstance(build_duty_provider(settings), SiteDutyProvider)
    assert isinstance(build_messenger(settings), WeComMessenger)
    with TestClient(create_app(settings)) as client:
        health = client.get("/api/health").json()
        assert health["runtime_mode"] == "production" and health["test_tools_enabled"] is False
        assert health["collection_source"] == health["duty_source"] == "upstream"
        assert health["push_mode"] == "wecom-unconfigured" and health["push_group"] == ""
        record = client.post("/api/handovers/current", json={"handover": "evening"}).json()
        assert record["runtime_mode"] == record["snapshot"]["runtime_mode"] == "production"
        assert {item["status"] for item in record["snapshot"]["requests"]} == {"unconfigured"}
        assert get(client, record)["snapshot"]["raw"] == {}
        error = action(client, record, "/submit", status=422)
        assert error["error"]["code"] == "COLLECTION_FAILED"


@pytest.mark.parametrize("mode,dependency", [("demo", "collector"), ("production", "collector"),
                                              ("demo", "messenger"), ("production", "messenger")])
def test_app_rejects_cross_mode_dependency_injection_before_opening_database(tmp_path, mode, dependency):
    settings = Settings(runtime_mode=mode, database=tmp_path / "never-created.sqlite3")
    opposite = Settings(runtime_mode="production" if mode == "demo" else "demo")
    injection = {dependency: build_collector(opposite) if dependency == "collector" else build_messenger(opposite)}
    with pytest.raises(ValueError, match="运行模式不一致"):
        create_app(settings, **injection)
    assert not settings.database.exists()


@pytest.mark.parametrize("value,expected", [([], "ok"), (None, "no_data"), ({}, "error"), ([1], "error"), ("raw response", "error")])
def test_production_distinguishes_empty_no_result_and_invalid_structure(monkeypatch, value, expected):
    monkeypatch.setattr(site_adapters, "collect_inspection", lambda day, handover: value)
    monkeypatch.setattr(site_adapters, "collect_alerts", lambda day, handover: [])
    monkeypatch.setattr(site_adapters, "collect_changes", lambda day, handover: [])
    monkeypatch.setattr(site_adapters, "collect_todos", lambda day, handover: [])
    monkeypatch.setattr(site_adapters, "get_duty", lambda day: {"day_shift": [], "night_shift": []})
    snapshot = collect_snapshot(SiteCollector(), SiteDutyProvider(), DAY, "morning", "sample", "production")
    request = next(item for item in snapshot["requests"] if item["key"] == "inspection")
    assert request["status"] == expected
    assert ("inspection" in snapshot["raw"]) is (expected == "ok")
    assert all(item["status"] == "ok" for item in snapshot["requests"] if item["key"] != "inspection")


def test_changes_keeps_existing_grouped_contract(monkeypatch):
    value = {key: [] for key in ("preAuditList", "todoCountList", "doingList", "finishedList", "elseList")}
    monkeypatch.setattr(site_adapters, "collect_changes", lambda day, handover: value)
    assert SiteCollector().collect("changes", DAY, "evening", "sample") == value


@pytest.mark.parametrize("handover", ["morning", "evening"])
@pytest.mark.parametrize("duty_fails", [False, True])
def test_duty_finishes_before_alerts_and_production_events(tmp_path, monkeypatch, handover, duty_fails):
    calls = []

    def roster(day):
        calls.append(day)
        if duty_fails and day == DAY:
            raise IntegrationUnavailable("排班暂不可用")
        return {"day_shift": [], "night_shift": []}

    def alerts(day, handover):
        calls.append("alerts")
        return []

    def events(day, handover):
        calls.append("events")
        return []

    monkeypatch.setattr(site_adapters, "get_duty", roster)
    monkeypatch.setattr(site_adapters, "collect_alerts", alerts)
    monkeypatch.setattr(site_adapters, "collect_alert_events", events)
    settings = Settings(runtime_mode="production", database=tmp_path / "collection.sqlite3")
    service = create_app(settings).extensions["handover_service"]
    snapshot = service.collect(DAY, handover, "sample")

    duty_days = [DAY - timedelta(days=1), DAY] if handover == "morning" else [DAY]
    assert calls == duty_days + ["alerts", "events"]
    statuses = {item["key"]: item["status"] for item in snapshot["requests"]}
    assert statuses["duty"] == ("error" if duty_fails else "ok")
    assert statuses["alerts"] == snapshot["supplemental"]["alert_events"]["status"] == "ok"


@pytest.mark.parametrize("failure,status", [
    (IntegrationNotConfigured("secret-token"), "unconfigured"),
    (IntegrationNoData("secret-token"), "no_data"),
    (RuntimeError("secret-token"), "error"),
])
def test_adapter_errors_are_safe_and_never_expose_the_exception(monkeypatch, failure, status):
    def broken(day, handover):
        raise failure
    monkeypatch.setattr(site_adapters, "collect_alerts", broken)
    snapshot = collect_snapshot(SiteCollector(), SiteDutyProvider(), DAY, "evening", "sample", "production")
    assert next(item["status"] for item in snapshot["requests"] if item["key"] == "alerts") == status
    assert "secret-token" not in json.dumps(snapshot)


def test_schedule_never_requests_without_credentials():
    session = Mock()
    with pytest.raises(IntegrationNotConfigured):
        ScheduleDutyProvider(lambda: "", session, url="https://schedule.invalid/query").roster(DAY)
    session.get.assert_not_called()


def test_schedule_url_is_configurable_without_editing_the_adapter(monkeypatch):
    response, session = Mock(), Mock()
    response.json.return_value = {"data": {"m": [], "n": []}}
    session.get.return_value = response
    monkeypatch.setattr(site_config, "DUTY_URL", "https://schedule.invalid/query")
    ScheduleDutyProvider(lambda: "test-only-token", session).roster(DAY)
    assert session.get.call_args[0][0] == "https://schedule.invalid/query"
    session.reset_mock()
    with pytest.raises(IntegrationNotConfigured):
        ScheduleDutyProvider(lambda: "test-only-token", session, url="").roster(DAY)
    session.get.assert_not_called()


def test_robot_verifier_requires_explicit_configuration():
    settings = Settings(runtime_mode="production", robot_url="https://gateway.invalid/send", robot_group_id="123")
    sender = build_messenger(settings)
    assert sender.verify_response is site_adapters.verify_robot_response
    assert sender.mode == "wecom-unconfigured"
    explicit = build_messenger(Settings(runtime_mode="production", robot_url=settings.robot_url, robot_group_id="123",
                                        robot_response_verifier_configured=True))
    assert explicit.mode == "wecom"
    response = Mock(status_code=200)
    response.json.return_value = {}
    assert explicit.verify_response(response) == "unknown"


def test_explicit_robot_response_function_overrides_default(monkeypatch):
    callback = lambda response: "sent"
    monkeypatch.setattr(site_adapters, "verify_robot_response", callback)
    sender = build_messenger(Settings(runtime_mode="production", robot_url="https://gateway.invalid/send", robot_group_id="123",
                                      robot_response_verifier="backend.site_adapters:verify_robot_response"))
    assert sender.mode == "wecom" and sender.verify_response is callback


def test_from_env_enables_verified_response_contract_but_still_requires_a_target(monkeypatch):
    for name in ("OPS_MODE", "OPS_ROBOT_URL", "OPS_ROBOT_GROUP_ID", "OPS_ROBOT_RESPONSE_VERIFIER"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(site_config, "RUN_MODE", "production")
    monkeypatch.setattr(site_config, "ROBOT_URL", "")
    monkeypatch.setattr(site_config, "ROBOT_GROUP_ID", "")
    settings = Settings.from_env()
    assert settings.robot_response_verifier_configured is True
    assert build_messenger(settings).mode == "wecom-unconfigured"
    monkeypatch.setenv("OPS_ROBOT_URL", "https://gateway.invalid/send")
    monkeypatch.setenv("OPS_ROBOT_GROUP_ID", "123")
    assert build_messenger(Settings.from_env()).mode == "wecom"


@pytest.mark.parametrize("source,target", [("demo", "production"), ("production", "demo")])
def test_database_cannot_cross_runtime_modes_and_rejection_does_not_modify_it(tmp_path, source, target):
    path = tmp_path / "isolated.sqlite3"
    store = Store(path)
    store.initialize(source)
    with sqlite3.connect(path) as connection:
        connection.execute("INSERT INTO push_settings VALUES(1,'123',1,'timestamp')")
        connection.commit()
        connection.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    before = path.read_bytes()
    with pytest.raises(DomainError) as failure:
        store.initialize(target)
    assert failure.value.code == "DATABASE_MODE_MISMATCH"
    assert path.read_bytes() == before
    with sqlite3.connect(path) as connection:
        assert connection.execute("SELECT group_id FROM push_settings").fetchone()[0] == "123"


def test_production_refuses_nonempty_unmarked_legacy_database_but_demo_can_adopt(tmp_path):
    path = tmp_path / "legacy.sqlite3"
    with sqlite3.connect(path) as connection:
        connection.execute("CREATE TABLE old_data(value TEXT)")
        connection.execute("INSERT INTO old_data VALUES('preserve')")
    before = path.read_bytes()
    with pytest.raises(DomainError) as failure:
        Store(path).initialize("production")
    assert failure.value.code == "DATABASE_MODE_UNKNOWN"
    assert path.read_bytes() == before
    Store(path).initialize("demo")
    with sqlite3.connect(path) as connection:
        assert connection.execute("SELECT value FROM old_data").fetchone()[0] == "preserve"
        assert connection.execute("SELECT value FROM runtime_metadata WHERE key='runtime_mode'").fetchone()[0] == "demo"


def test_empty_unmarked_database_can_be_initialized_for_production(tmp_path):
    path = tmp_path / "empty.sqlite3"
    with sqlite3.connect(path) as connection:
        connection.execute("CREATE TABLE empty_data(value TEXT)")
    Store(path).initialize("production")
    with sqlite3.connect(path) as connection:
        assert connection.execute("SELECT value FROM runtime_metadata WHERE key='runtime_mode'").fetchone()[0] == "production"


@pytest.mark.parametrize("fields", [
    {"advice_state": "adopt"}, {"advice_state": "ignore"},
    {"manuals": [{"title": "不可注入", "owner": "测试", "source": "AI 演示"}]},
])
def test_production_rejects_ai_demo_content_without_mutation(tmp_path, fields):
    with TestClient(production_app(Settings(runtime_mode="production", database=tmp_path / "production.sqlite3", environment="test"))) as client:
        record = client.post("/api/handovers/current").json()
        error = action(client, record, "", fields, method="PATCH", status=403)
        assert error["error"]["code"] == "DEMO_CONTENT_DISABLED"
        assert get(client, record)["version"] == record["version"]
        error = action(client, record, "/deliveries/brief", {"failure_mode": "brief-failed"}, status=403)
        assert error["error"]["code"] == "TEST_TOOLS_DISABLED"
        assert get(client, record)["delivery_history"] == []


@pytest.mark.parametrize("field", ["record", "snapshot", "source"])
def test_production_api_rejects_a_demo_record_even_in_a_production_marked_database(tmp_path, field):
    path = tmp_path / "production.sqlite3"
    with TestClient(production_app(Settings(runtime_mode="production", database=path))) as client:
        record = client.post("/api/handovers/current").json()
        with sqlite3.connect(path) as connection:
            body = json.loads(connection.execute("SELECT body FROM handovers WHERE id=?", (record["id"],)).fetchone()[0])
            if field == "record":
                body["runtime_mode"] = "demo"
            elif field == "snapshot":
                body["snapshot"]["runtime_mode"] = "demo"
            else:
                body["snapshot"]["source"] = "sample"
            connection.execute("UPDATE handovers SET body=? WHERE id=?", (json.dumps(body), record["id"]))
        for path_suffix in ("", "/summary", "/activity", "/versions/1"):
            response = client.get("/api/handovers/" + record["id"] + path_suffix)
            assert response.status_code == 409, response.text
            assert response.json()["error"]["code"] == "RUNTIME_MODE_MISMATCH"
        assert client.post("/api/handovers/current").status_code == 409


def test_production_versions_and_completed_round_keep_their_identity_and_optional_gaps(tmp_path):
    settings = Settings(runtime_mode="production", database=tmp_path / "production.sqlite3",
                        robot_url="https://gateway.invalid/send", robot_group_id="123")
    sender = WeComMessenger(settings, session=Session(), verify_response=lambda response: "sent")
    with TestClient(production_app(settings, messenger=sender)) as client:
        record = client.post("/api/handovers/current").json()
        record = action(client, record, "", {"manuals": [{"title": "值班补充", "owner": "测试"}]}, method="PATCH")
        for revision in (1, 2):
            version = client.get(f"/api/handovers/{record['id']}/versions/{revision}").json()
            assert version["runtime_mode"] == version["snapshot"]["runtime_mode"] == "production"
            assert all(value["status"] == "unconfigured" for value in version["snapshot"]["supplemental"].values())
        record = submit(client, record)
        record = check_remaining(client, record)
        record = action(client, record, "/confirm")
        archived = client.get(f"/api/handovers/{record['id']}/rounds/{record['round']}").json()
        assert archived["runtime_mode"] == archived["snapshot"]["runtime_mode"] == "production"
        assert all(value["status"] == "unconfigured" for value in archived["snapshot"]["supplemental"].values())
        summary = client.get(f"/api/handovers/{record['id']}/summary").json()
        assert summary["round_history"][0]["runtime_mode"] == "production"
        assert summary["snapshot"]["supplemental"] == archived["snapshot"]["supplemental"]


def test_unknown_legacy_snapshot_source_does_not_gain_demo_supplemental_values(tmp_path):
    path = tmp_path / "legacy.sqlite3"
    with TestClient(create_app(Settings(database=path))) as client:
        record = client.post("/api/handovers/current").json()
        with sqlite3.connect(path) as connection:
            body = json.loads(connection.execute("SELECT body FROM handovers WHERE id=?", (record["id"],)).fetchone()[0])
            body.pop("runtime_mode")
            body["snapshot"].pop("runtime_mode")
            body["snapshot"].pop("supplemental")
            body["snapshot"]["source"] = "unknown"
            connection.execute("UPDATE handovers SET body=? WHERE id=?", (json.dumps(body), record["id"]))
        loaded = get(client, record)
        assert all(value["status"] == "unconfigured" and value["data"] is None
                   for value in loaded["snapshot"]["supplemental"].values())


@pytest.mark.parametrize("help_url,feedback_url,calendar_url,signin_url", [
    ("", "", None, None), ("", "", "", ""),
    ("https://support.example.invalid/guide", "https://support.example.invalid/feedback", "https://schedule.example.invalid/calendar", "https://schedule.example.invalid/signin"),
])
def test_header_support_links_follow_deployment_config(tmp_path, monkeypatch, help_url, feedback_url, calendar_url, signin_url):
    monkeypatch.setenv("OPS_MODE", "demo")
    monkeypatch.setenv("OPS_DB_PATH", str(tmp_path / "support-links.sqlite3"))
    monkeypatch.setattr(site_config, "HELP_URL", help_url)
    monkeypatch.setattr(site_config, "FEEDBACK_URL", feedback_url)
    if calendar_url is None:
        monkeypatch.delattr(site_config, "DUTY_CALENDAR_URL", raising=False)
    else:
        monkeypatch.setattr(site_config, "DUTY_CALENDAR_URL", calendar_url, raising=False)
    if signin_url is None:
        monkeypatch.delattr(site_config, "DUTY_SIGNIN_URL", raising=False)
    else:
        monkeypatch.setattr(site_config, "DUTY_SIGNIN_URL", signin_url, raising=False)
    with TestClient(create_app(Settings.from_env())) as client:
        response = client.get("/api/options")
        assert response.status_code == 200
        options = response.json()
        assert options["help_url"] == help_url
        assert options["feedback_url"] == feedback_url
        assert options["duty_calendar_url"] == (calendar_url or "")
        assert options["duty_signin_url"] == (signin_url or "")
        assert options["runtime_mode"] == "demo" and options["push_mode"] == "simulated"
