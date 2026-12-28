"""Background collection caches data; only an explicit, versioned apply changes a handover."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from threading import Event
from types import SimpleNamespace

import pytest

from backend.app.config import Settings
from backend.app.errors import IntegrationUnavailable
from backend.app.integrations.duty import A_POST, CST, member_key
from backend.app.integrations.messaging import SimulatedMessenger
from backend.app.main import create_app
from backend.tests.client import TestClient
from backend.tests.test_handover_api import (action, check_remaining, create, get,
                                            historical_rejection, manual, start, submit)


class Clock:
    def __init__(self):
        self.value = datetime(2026, 11, 9, 9, 0, tzinfo=CST)

    def __call__(self):
        return self.value

    def advance(self, **kwargs):
        self.value += timedelta(**kwargs)


class Collector:
    source = "sample"

    def __init__(self):
        self.calls = []
        self.partial = False
        self.started = None
        self.release = None

    def collect(self, key, day, handover, scenario):
        self.calls.append((day.isoformat(), handover, key))
        if self.started is not None:
            self.started.set()
            assert self.release.wait(5), "test collection was never released"
        if self.partial and key == "alerts":
            raise IntegrationUnavailable("private-upstream-token")
        if key == "inspection":
            return [{"system": "SYS", "rule_name": "连接检查", "analyse_status": "待核实", "check_result": "连接数偏高"}]
        return []


class Duty:
    source = "sample"

    def __init__(self):
        self.replace_day_person = False

    def roster(self, day, handover_date, scenario):
        return {shift: [{"teamName": A_POST, "userName": "测试值班", "mobilePhone": "13800009999",
                         "userAccount": shift + ("-replacement" if self.replace_day_person and shift == "day_shift" else "")}]
                for shift in ("day_shift", "night_shift")}


class Messenger(SimulatedMessenger):
    def __init__(self):
        self.sent = []

    def send_text(self, content, **kwargs):
        self.sent.append(("text", kwargs["task_id"]))
        return super().send_text(content, **kwargs)

    def send_image(self, content, **kwargs):
        self.sent.append(("image", kwargs["task_id"]))
        return super().send_image(content, **kwargs)


@pytest.fixture
def context(tmp_path, monkeypatch):
    clock, collector, duty, sender = Clock(), Collector(), Duty(), Messenger()

    class FixedDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return clock().astimezone(tz) if tz else clock().replace(tzinfo=None)

    for module in ("backend.app.main", "backend.app.domain", "backend.app.integrations.collection"):
        monkeypatch.setattr(module + ".datetime", FixedDateTime)

    def supplemental(mode, day, handover):
        def ready(data):
            return {"status": "ok", "source": "sample", "message": "测试采集", "data": data}
        result = {"batch": ready([{"system": "SYS", "region": "A", "is_abnormal": False, "job_remains": 0, "ignore_detail": ""}]),
                  "online": ready([{"code": "SYS", "name": "测试系统", "flows": [], "autoSwitch": None}]),
                  "maintenance": ready([]), "alert_events": ready([])}
        if handover == "evening":
            result["rights"] = ready({"orders": [], "systems": {}})
        return result

    monkeypatch.setattr("backend.app.service.collect_supplemental", supplemental)
    settings = Settings(database=tmp_path / "auto-collection.sqlite3", environment="test")
    app = create_app(settings, collector=collector, duty_provider=duty, messenger=sender)
    service = app.extensions["handover_service"]
    service.auto_collection.clock = clock
    service.reminders.clock = clock
    with TestClient(app) as client:
        yield SimpleNamespace(client=client, service=service, auto=service.auto_collection, clock=clock,
                              collector=collector, duty=duty, sender=sender, settings=settings)


def current(context, handover="morning"):
    response = context.client.post("/api/handovers/current", json={"handover": handover})
    assert response.status_code == 200, response.text
    return get(context.client, response.json())


def collection(context, record):
    response = context.client.get("/api/handovers/" + record["id"] + "/collection")
    assert response.status_code == 200, response.text
    return response.json()


def configure(context, enabled=True, minutes=15, version=0, status=200):
    response = context.client.put("/api/settings/collection", json={
        "expected_version": version, "enabled": enabled, "interval_minutes": minutes})
    assert response.status_code == status, response.text
    return response.json()


def apply(context, record, cache_id, status=200):
    response = context.client.post("/api/handovers/" + record["id"] + "/apply-collection?compact=true", json={
        "expected_version": record["version"], "cache_id": cache_id})
    assert response.status_code == status, response.text
    return response.json()


def protected_tables(context):
    with context.service.store.connection() as connection:
        names = [row["name"] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")
                 if row["name"] in ("handovers", "snapshots", "events", "deliveries", "round_history") or row["name"].startswith("reminder_")]
        return {name: sorted((tuple(row) for row in connection.execute(
            'SELECT * FROM "' + name.replace('"', '""') + '"')), key=repr) for name in names}


def collect_newer(context):
    context.clock.advance(seconds=1)
    return context.auto.tick()


def test_defaults_report_unknown_worker_and_first_tick_collects_without_creating_handovers(context):
    initial = context.client.get("/api/settings/collection").json()
    assert {key: initial[key] for key in ("enabled", "interval_minutes", "version", "updated_at")} == {
        "enabled": True, "interval_minutes": 15, "version": 0, "updated_at": None}
    assert initial["worker"]["status"] == "unknown" and initial["worker"]["last_seen_at"] is None
    before = protected_tables(context)
    result = context.auto.tick()
    assert result["collected"] == 2 and result["status"] == "ok"
    assert {call[:2] for call in context.collector.calls} == {("2026-11-09", "morning"), ("2026-11-09", "evening")}
    assert protected_tables(context) == before and context.sender.sent == []
    assert context.client.get("/api/handovers").json() == []
    settings = context.client.get("/api/settings/collection").json()
    assert settings["worker"]["status"] == "online" and settings["worker"]["last_seen_at"]
    assert settings["last_status"] == "ok" and settings["last_run_at"] and settings["next_due_at"]
    assert settings["next_due_at"] == (context.clock() + timedelta(minutes=15)).isoformat(timespec="seconds")


def test_stale_worker_heartbeat_is_offline_until_another_tick_without_forcing_collection(context):
    context.auto.tick()
    before = context.client.get("/api/settings/collection").json()
    calls = len(context.collector.calls)
    context.clock.advance(seconds=91)
    offline = context.client.get("/api/settings/collection").json()
    assert offline["worker"]["status"] == "offline"
    assert offline["worker"]["last_seen_at"] == before["worker"]["last_seen_at"]
    assert context.auto.tick()["skipped"] is True
    assert context.client.get("/api/settings/collection").json()["worker"]["status"] == "online"
    assert len(context.collector.calls) == calls


@pytest.mark.parametrize("field,value", [("interval_minutes", 0), ("interval_minutes", 1441),
    ("interval_minutes", 1.5), ("interval_minutes", True), ("interval_minutes", None),
    ("enabled", None), ("enabled", {}), ("expected_version", -1), ("unexpected", True)])
def test_invalid_settings_do_not_change_schedule_or_call_sources(context, field, value):
    before = context.client.get("/api/settings/collection").json()
    response = context.client.put("/api/settings/collection", json={
        "expected_version": 0, "enabled": True, "interval_minutes": 15, field: value})
    assert response.status_code == 422, response.text
    assert context.client.get("/api/settings/collection").json() == before
    assert context.collector.calls == [] and context.sender.sent == []


def test_settings_persist_are_separate_and_conflicting_update_is_rejected(context):
    saved = configure(context, enabled=False, minutes=1440)
    assert saved["enabled"] is False and saved["interval_minutes"] == 1440 and saved["version"] == 1
    assert configure(context, minutes=1, status=409)["error"]["code"] == "STALE_SETTINGS"
    assert context.client.get("/api/settings/reminders").json()["version"] == 0
    assert context.client.get("/api/settings/push").json()["version"] == 0
    restarted = create_app(context.settings, collector=context.collector, duty_provider=context.duty, messenger=context.sender)
    restarted.extensions["handover_service"].auto_collection.clock = context.clock
    with TestClient(restarted) as client:
        assert client.get("/api/settings/collection").json() == saved


def test_disable_reenable_and_interval_change_control_due_time_without_catchup_bursts(context):
    configure(context, enabled=False)
    context.clock.advance(hours=3)
    assert context.auto.tick()["skipped"] is True and context.collector.calls == []
    configure(context, enabled=True, version=1)
    assert context.auto.tick()["collected"] == 2
    count = len(context.collector.calls)
    context.clock.advance(minutes=14, seconds=59)
    assert context.auto.tick()["skipped"] is True and len(context.collector.calls) == count
    context.clock.advance(seconds=1)
    assert context.auto.tick()["collected"] == 2
    configure(context, minutes=1, version=2)
    count = len(context.collector.calls)
    context.clock.advance(seconds=59)
    assert context.auto.tick()["skipped"] is True and len(context.collector.calls) == count
    context.clock.advance(hours=2)
    assert context.auto.tick()["collected"] == 2
    assert len(context.collector.calls) == count + 8
    assert context.auto.tick()["skipped"] is True


def test_two_worker_instances_cannot_collect_same_due_cycle_twice(context):
    restarted = create_app(context.settings, collector=context.collector, duty_provider=context.duty, messenger=context.sender)
    other = restarted.extensions["handover_service"].auto_collection
    other.clock = context.clock
    context.collector.started, context.collector.release = Event(), Event()
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(context.auto.tick)
        try:
            assert context.collector.started.wait(2)
            second = pool.submit(other.tick)
            assert second.result(timeout=2)["skipped"] is True
        finally:
            context.collector.release.set()
        assert first.result(timeout=5)["collected"] == 2
    assert len(context.collector.calls) == 8
    assert context.sender.sent == []


def test_collection_only_updates_cache_and_isolated_status_reads_do_not_write(context):
    morning, evening = current(context), current(context, "evening")
    before = protected_tables(context)
    collect_newer(context)
    for record in (morning, evening):
        status = collection(context, record)
        assert status["available"] is True and status["can_apply"] is True
        assert status["status"] == "ok" and status["source"] == "sample"
        assert status["fetched_at"] > record["snapshot"]["fetched_at"]
        assert get(context.client, record)["version"] == record["version"]
    assert collection(context, morning)["cache_id"] != collection(context, evening)["cache_id"]
    assert protected_tables(context) == before and context.sender.sent == []


def test_historical_noncurrent_and_previous_day_records_never_offer_cache(context):
    today = current(context)
    manual_record = create(context.client, day="2026-11-09", scenario="sample")
    history = create(context.client, day="2026-11-08", scenario="sample")
    collect_newer(context)
    token = collection(context, today)["cache_id"]
    for record in (manual_record, history):
        assert collection(context, record)["available"] is False
        assert collection(context, record)["can_apply"] is False
        assert apply(context, record, token, status=409)["error"]["code"] == "COLLECTION_NOT_APPLICABLE"
    context.clock.advance(days=1)
    context.collector.calls.clear()
    assert context.auto.tick()["collected"] == 2
    assert {call[0] for call in context.collector.calls} == {"2026-11-10"}
    assert collection(context, today)["available"] is False
    assert apply(context, today, token, status=409)["error"]["code"] == "COLLECTION_NOT_APPLICABLE"


def test_cache_no_newer_than_saved_snapshot_does_not_prompt_or_apply(context):
    record = current(context)
    collect_newer(context)
    token = collection(context, record)["cache_id"]
    context.clock.advance(seconds=1)
    record = action(context.client, record, "/recollect")
    before = protected_tables(context)
    status = collection(context, record)
    assert status["available"] is False and status["can_apply"] is False
    assert apply(context, record, token, status=409)["error"]["code"] == "COLLECTION_UNAVAILABLE"
    assert protected_tables(context) == before


def test_cache_with_equal_collection_time_is_not_advertised_as_new(context):
    record = current(context)
    context.auto.tick()
    status = collection(context, record)
    assert status["available"] is False and status["can_apply"] is False


def test_partial_collection_is_identified_and_does_not_claim_all_sources_succeeded(context):
    record = current(context)
    context.collector.partial = True
    result = collect_newer(context)
    status = collection(context, record)
    assert result["status"] == status["status"] == "partial"
    assert status["available"] is True and status["can_apply"] is True
    assert "private-upstream-token" not in str(status)
    apply(context, record, status["cache_id"])
    saved = get(context.client, record)
    assert next(row for row in saved["snapshot"]["requests"] if row["key"] == "alerts")["status"] == "error"
    assert context.sender.sent == []


def test_failed_collection_has_no_applicable_snapshot_and_hides_exception_text(context, monkeypatch):
    record = current(context)

    def fail(*args):
        raise RuntimeError("private-collector-url private-credential")

    monkeypatch.setattr(context.service, "collect", fail)
    before = protected_tables(context)
    result = collect_newer(context)
    status = collection(context, record)
    assert result["status"] == status["status"] == "error"
    assert status["available"] is False and status["can_apply"] is False
    assert "private-" not in str(status)
    assert protected_tables(context) == before and context.sender.sent == []


@pytest.mark.parametrize("phase", ["DRAFT", "REJECTED"])
def test_explicit_apply_preserves_manuals_and_valid_people_resets_review_and_keeps_history(context, phase):
    record = current(context)
    picks = {role: member_key(record["snapshot"]["duty"][role]["members"][0]) for role in ("outgoing", "incoming")}
    record = action(context.client, record, "", {"manuals": [manual()], "picks": picks,
        "exception_reasons": {record["exception_items"][0]["id"]: "根因待查，已导出连接日志"}}, method="PATCH")
    with context.service.store.connection(write=True) as connection:
        seeded = context.service.store.get(connection, record["id"])
        seeded.update(phase=phase, checks={record["items"][0]["id"]: True}, notes={record["items"][0]["id"]: "旧核对批注"})
        if phase == "REJECTED":
            seeded["rejection"] = {"category": "需补充材料", "reason": "请补充当前进度"}
        context.service.store.save(connection, seeded)
    record = get(context.client, record)
    old_snapshot = record["snapshot"]
    context.duty.replace_day_person = True
    collect_newer(context)
    status = collection(context, record)
    updated = apply(context, record, status["cache_id"])
    assert "summary" in updated and "raw" not in updated["snapshot"]
    saved = get(context.client, record)
    assert saved["revision"] == record["revision"] + 1 and saved["version"] > record["version"]
    assert saved["manuals"] == record["manuals"] and saved["picks"] == {"outgoing": picks["outgoing"]}
    assert saved["checks"] == saved["notes"] == {}
    # V5.2 carries over filled exception reasons across recollection/apply for matching items and marks them for verification.
    assert len(saved["exception_reasons"]) == 1 and len(saved["inherited_reason_ids"]) == 1
    assert saved["snapshot"]["fetched_at"] == status["fetched_at"]
    archived = context.client.get("/api/handovers/{}/versions/{}".format(record["id"], record["revision"])).json()
    assert archived["snapshot"] == old_snapshot
    assert collection(context, saved)["available"] is False and context.sender.sent == []


@pytest.mark.parametrize("phase", ["READY", "PENDING_CONFIRM", "CONFIRMED"])
def test_frozen_phases_refuse_apply_without_changing_records_or_sending(context, phase):
    record = current(context)
    record = start(context.client, record) if phase == "READY" else submit(context.client, record)
    if phase == "CONFIRMED":
        record = action(context.client, check_remaining(context.client, record), "/confirm")
    collect_newer(context)
    status = collection(context, record)
    assert status["can_apply"] is False
    before, sent = protected_tables(context), list(context.sender.sent)
    assert apply(context, record, status["cache_id"], status=409)["error"]["code"] == "COLLECTION_NOT_APPLICABLE"
    assert protected_tables(context) == before and context.sender.sent == sent


def test_rejected_record_with_current_rejection_notice_is_still_frozen(context):
    record = historical_rejection(context.client, submit(context.client, current(context)), "请补充")
    record = action(context.client, record, "/deliveries/notice")
    collect_newer(context)
    status = collection(context, record)
    before = protected_tables(context)
    assert status["can_apply"] is False
    assert apply(context, record, status["cache_id"], status=409)["error"]["code"] == "COLLECTION_NOT_APPLICABLE"
    assert protected_tables(context) == before


def test_rejected_record_can_apply_after_completed_previous_handover_deliveries(context):
    record = historical_rejection(context.client, submit(context.client, current(context)), "请补充")
    old_deliveries, sent = record["delivery_history"], list(context.sender.sent)
    assert len(old_deliveries) == 2 and all(row["status"] == "success" for row in old_deliveries)
    collect_newer(context)
    status = collection(context, record)
    assert status["can_apply"] is True
    apply(context, record, status["cache_id"])
    saved = get(context.client, record)
    assert saved["revision"] == record["revision"] + 1
    assert saved["delivery_history"] == old_deliveries
    assert context.sender.sent == sent


@pytest.mark.parametrize("delivery_status", ["failed", "unknown", "sending"])
def test_unresolved_old_delivery_is_not_treated_as_completed_when_rejected(context, delivery_status):
    record = historical_rejection(context.client, submit(context.client, current(context)), "请补充")
    with context.service.store.connection(write=True) as connection:
        connection.execute("UPDATE deliveries SET status=? WHERE handover_id=? AND kind='brief'",
                           (delivery_status, record["id"]))
    collect_newer(context)
    status = collection(context, record)
    before = protected_tables(context)
    assert status["can_apply"] is False
    assert apply(context, record, status["cache_id"], status=409)["error"]["code"] == "COLLECTION_NOT_APPLICABLE"
    assert protected_tables(context) == before


def test_stale_record_version_cache_token_and_wrong_direction_are_rejected_atomically(context):
    record, evening = current(context), current(context, "evening")
    collect_newer(context)
    token = collection(context, record)["cache_id"]
    before = protected_tables(context)
    assert apply(context, evening, token, status=409)["error"]["code"] == "STALE_COLLECTION_CACHE"
    assert protected_tables(context) == before
    revised = action(context.client, record, "", {"manuals": [manual()]}, method="PATCH")
    before = protected_tables(context)
    assert apply(context, record, token, status=409)["error"]["code"] == "STALE_VERSION"
    assert protected_tables(context) == before
    context.clock.advance(minutes=15)
    assert context.auto.tick()["collected"] == 2
    assert collection(context, revised)["cache_id"] != token
    before = protected_tables(context)
    assert apply(context, revised, token, status=409)["error"]["code"] == "STALE_COLLECTION_CACHE"
    assert protected_tables(context) == before and context.sender.sent == []


def test_concurrent_apply_of_same_cache_has_only_one_winner(context):
    record = current(context)
    collect_newer(context)
    token = collection(context, record)["cache_id"]
    path = "/api/handovers/" + record["id"] + "/apply-collection?compact=true"
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(lambda _: context.client.post(path, json={
            "expected_version": record["version"], "cache_id": token}), range(2)))
    assert sorted(response.status_code for response in responses) == [200, 409]
    saved = get(context.client, record)
    assert saved["revision"] == record["revision"] + 1
    assert len(saved["versions"]) == len(record["versions"]) + 1
    assert context.sender.sent == []
