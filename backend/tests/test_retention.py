"""Retention tests only operate on tmp_path SQLite databases, never preview/runtime data."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import json
import sqlite3
from threading import Event
from types import SimpleNamespace
from uuid import uuid4

import pytest

from backend.app.config import Settings
from backend.app.integrations.duty import CST
from backend.app.integrations.messaging import SimulatedMessenger
from backend.app.main import create_app
from backend.app.retention import FAILURE_MESSAGE, HistoryRetentionService
from backend.tests.client import TestClient


class Clock:
    def __init__(self):
        self.value = datetime(2026, 11, 9, 9, 0, tzinfo=CST)

    def __call__(self):
        return self.value

    def advance(self, **kwargs):
        self.value += timedelta(**kwargs)


class NoSource:
    source = "sample"

    def collect(self, *args, **kwargs):
        raise AssertionError("retention must not collect upstream data")

    roster = collect


class NoMessenger(SimulatedMessenger):
    def send_text(self, *args, **kwargs):
        raise AssertionError("retention must not send notifications")

    send_image = send_text


@pytest.fixture
def context(tmp_path, monkeypatch):
    settings = Settings(database=tmp_path / "retention.sqlite3", environment="test")
    source, clock = NoSource(), Clock()
    app = create_app(settings, collector=source, duty_provider=source, messenger=NoMessenger(), recover_pushes=False)
    service = app.extensions["handover_service"]
    service.retention.clock = clock
    service.auto_collection.clock = clock

    def forbidden(*args, **kwargs):
        raise AssertionError("retention must not recover, remind, collect, or push")

    monkeypatch.setattr(service, "collect", forbidden)
    monkeypatch.setattr(service.store, "recover_interrupted_pushes", forbidden)
    for name in ("tick", "stop", "start", "recover_expired"):
        monkeypatch.setattr(service.reminders, name, forbidden)
    with TestClient(app) as client:
        yield SimpleNamespace(client=client, service=service, store=service.store,
                              retention=service.retention, clock=clock, settings=settings)


def seed(context, day="2026-10-26", *, record_id=None, phase="CONFIRMED", deleted=False, created_at="2026-11-09T09:00:00+08:00"):
    record_id = record_id or uuid4().hex
    marker = "private-body-" + record_id
    body = {"id": record_id, "handover_date": day, "phase": phase, "checks": {"a": True},
            "notes": {"a": marker}, "exception_reasons": {"a": marker}, "snapshot": {"private": marker}}
    with context.store.connection(write=True) as connection:
        connection.execute("INSERT INTO handovers(id,request_id,handover_date,handover,phase,revision,version,created_at,updated_at,body,deleted_at) "
                           "VALUES(?,?,?,'morning',?,1,1,?,?,?,?)",
                           (record_id, uuid4().hex, day, phase, created_at, created_at, json.dumps(body), created_at if deleted else None))
    return record_id


def children(context, record_id, *, delivery="success", reminder="waiting"):
    stamp, marker = "2026-10-26T09:00:00+08:00", "private-body-" + record_id
    with context.store.connection(write=True) as connection:
        connection.execute("INSERT INTO snapshots(handover_id,revision,created_at,body) VALUES(?,1,?,?)", (record_id, stamp, marker))
        connection.execute("INSERT INTO events(handover_id,at,message) VALUES(?,?,?)", (record_id, stamp, marker))
        connection.execute("INSERT INTO round_history(handover_id,round,revision,archived_at,body) VALUES(?,1,1,?,?)", (record_id, stamp, marker))
        connection.execute("INSERT INTO deliveries(task_id,handover_id,revision,stage,kind,status,content,content_hash,receipt,created_at,updated_at) "
                           "VALUES(?,?,1,'handover-1','notice',?,?,'fixture',?,?,?)",
                           (record_id + ":notice", record_id, delivery, marker, marker, stamp, stamp))
        connection.execute("INSERT INTO reminder_schedules(handover_id,revision,round,state,started_at,group_id,recipients,updated_at) "
                           "VALUES(?,1,1,?,?,'fixture',?,?)", (record_id, reminder, stamp, marker, stamp))


def legacy_reviews(context, record_ids):
    with context.store.connection(write=True) as connection:
        # Exact retired table/relationship structure verified from HEAD's store.py.
        connection.execute("CREATE TABLE reason_reviews (id TEXT PRIMARY KEY,version INTEGER NOT NULL,"
                           "handover_id TEXT NOT NULL REFERENCES handovers(id),handover_date TEXT NOT NULL,handover TEXT NOT NULL,"
                           "revision INTEGER NOT NULL,item_id TEXT NOT NULL,item_group TEXT NOT NULL,title TEXT NOT NULL,"
                           "original_reason TEXT NOT NULL,status TEXT NOT NULL CHECK(status IN ('pending','review','resolved')),"
                           "message TEXT NOT NULL,due_at TEXT,requested_due_at TEXT,created_at TEXT NOT NULL,updated_at TEXT NOT NULL,"
                           "people TEXT NOT NULL,runtime_mode TEXT NOT NULL,UNIQUE(handover_id,revision,item_id))")
        connection.execute("CREATE TABLE reason_review_events (id INTEGER PRIMARY KEY AUTOINCREMENT,"
                           "review_id TEXT NOT NULL REFERENCES reason_reviews(id),action TEXT NOT NULL,content TEXT NOT NULL,at TEXT NOT NULL)")
        for record_id in record_ids:
            review_id, marker = "review-" + record_id, "private-body-" + record_id
            connection.execute("INSERT INTO reason_reviews VALUES(?,1,?,'2026-10-26','morning',1,'item','inspection',?,?,'pending',?,NULL,NULL,?,?,?,'demo')",
                               (review_id, record_id, marker, marker, marker, "2026-10-26", "2026-10-26", marker))
            connection.execute("INSERT INTO reason_review_events(review_id,action,content,at) VALUES(?,'request',?,'2026-10-26')", (review_id, marker))


def ids(context):
    with context.store.connection() as connection:
        return {row["id"] for row in connection.execute("SELECT id FROM handovers")}


def database(context):
    with context.store.connection() as connection:
        names = [row["name"] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
        return {name: sorted((tuple(row) for row in connection.execute('SELECT * FROM "' + name.replace('"', '""') + '"')), key=repr) for name in names}


def configure(context, days=14, enabled=True, version=0, status=200):
    response = context.client.put("/api/settings/retention", json={
        "enabled": enabled, "retention_days": days, "expected_version": version})
    assert response.status_code == status, response.text
    return response.json()


def test_default_fourteen_dates_are_inclusive_and_settings_are_readonly(context):
    expired = seed(context, created_at="2026-11-09T08:00:00+08:00")
    kept = {seed(context, "2026-10-27", created_at="2020-01-01T00:00:00+08:00"),
            seed(context, "2026-11-09"), seed(context, "2026-11-10")}
    before = database(context)
    response = context.client.get("/api/settings/retention")
    assert response.status_code == 200, response.text
    value = response.json()
    assert {key: value[key] for key in ("enabled", "retention_days", "version", "updated_at", "cutoff_date")} == {
        "enabled": True, "retention_days": 14, "version": 0, "updated_at": None, "cutoff_date": "2026-10-27"}
    assert value["eligible_count"] == 1 and value["protected_count"] == 0
    assert value["worker"] == {"status": "unknown", "last_seen_at": None}
    assert value["last_run_at"] is None and value["last_deleted_count"] == value["last_skipped_count"] == 0
    assert database(context) == before
    result = context.retention.tick()
    assert result["ran"] is True and result["deleted"] == 1 and result["skipped"] == 0
    assert expired not in ids(context) and ids(context) == kept
    after = context.retention.settings()
    assert after["eligible_count"] == 0 and after["last_deleted_count"] == 1
    assert after["next_due_at"] == (context.clock() + timedelta(hours=1)).isoformat(timespec="seconds")
    assert after["worker"]["status"] == "online"


def test_cutoff_uses_beijing_date_even_when_clock_is_utc(context):
    context.clock.value = datetime(2026, 11, 9, 16, 1, tzinfo=timezone.utc)
    assert context.retention.settings()["cutoff_date"] == "2026-10-28"
    old, boundary = seed(context, "2026-10-27"), seed(context, "2026-10-28")
    assert context.retention.tick()["deleted"] == 1
    assert ids(context) == {boundary} and old not in ids(context)


def test_status_does_not_promise_execution_or_report_an_interrupted_run_as_active(context):
    saved = configure(context)
    assert saved["worker"]["status"] == "unknown"
    assert saved["message"] == "尚无自动清理执行记录。"
    with context.store.connection(write=True) as connection:
        connection.execute("UPDATE retention_state SET message=? WHERE id=1",
                           ("保留设置已保存，最早将在60秒后按新规则清理；本次保存未删除记录。",))
    before = database(context)
    assert context.retention.settings()["message"] == "尚无自动清理执行记录。"
    assert database(context) == before
    context.service.auto_collection.heartbeat()
    with context.store.connection(write=True) as connection:
        stamp = context.clock().isoformat(timespec="seconds")
        connection.execute("UPDATE retention_state SET run_started_at=?,last_run_at=? WHERE id=1", (stamp, stamp))
    assert context.retention.settings()["message"] == "正在分批清理到期记录，发送中的记录暂缓删除。"
    context.clock.advance(seconds=91)
    value = context.retention.settings()
    assert value["worker"]["status"] == "offline"
    assert value["message"] == "上次清理尚未完成，当前运行状态未确认。"


@pytest.mark.parametrize("field,value", [("retention_days", 0), ("retention_days", 3651), ("retention_days", True),
    ("retention_days", 1.5), ("retention_days", None), ("enabled", None), ("expected_version", -1), ("delete_now", True)])
def test_invalid_settings_never_delete_or_change_configuration(context, field, value):
    seed(context)
    before = database(context)
    response = context.client.put("/api/settings/retention", json={
        "enabled": True, "retention_days": 14, "expected_version": 0, field: value})
    assert response.status_code == 422, response.text
    assert database(context) == before


def test_configuration_save_only_schedules_cleanup_after_sixty_seconds_and_checks_version(context):
    expired, today = seed(context, "2026-11-08"), seed(context, "2026-11-09")
    saved = configure(context, days=1)
    assert saved["version"] == 1 and saved["cutoff_date"] == "2026-11-09"
    assert saved["eligible_count"] == 1 and ids(context) == {expired, today}
    assert saved["next_due_at"] == (context.clock() + timedelta(seconds=60)).isoformat(timespec="seconds")
    assert configure(context, days=3650, status=409)["error"]["code"] == "STALE_SETTINGS"
    assert context.retention.tick()["ran"] is False
    context.clock.advance(seconds=59)
    assert context.retention.tick()["ran"] is False and expired in ids(context)
    context.clock.advance(seconds=1)
    assert context.retention.tick()["deleted"] == 1 and ids(context) == {today}


def test_disable_persists_and_reenable_is_delayed_without_dependence_on_auto_collection(context):
    record_id = seed(context)
    saved = configure(context, days=3650, enabled=False)
    assert saved["retention_days"] == 3650 and saved["next_due_at"] is None
    other = HistoryRetentionService(context.service, context.clock)
    context.clock.advance(days=1)
    assert other.settings()["enabled"] is False and other.tick()["ran"] is False
    assert record_id in ids(context)
    context.service.auto_collection.update_settings(SimpleNamespace(enabled=False, interval_minutes=15, expected_version=0))
    configure(context, days=14, version=1)
    assert other.tick()["ran"] is False
    context.clock.advance(seconds=60)
    assert other.tick()["deleted"] == 1 and ids(context) == set()


def test_saving_new_policy_after_interrupted_run_still_waits_the_full_sixty_seconds(context):
    record_id = seed(context)
    with context.store.connection(write=True) as connection:
        connection.execute("INSERT INTO retention_state(id,run_started_at,next_due_at) VALUES(1,?,?)",
                           ("2026-11-09T08:00:00+08:00", "2026-11-09T08:00:00+08:00"))
    saved = configure(context, days=1)
    assert saved["next_due_at"] == "2026-11-09T09:01:00+08:00"
    restarted = HistoryRetentionService(context.service, context.clock)
    assert restarted.tick()["ran"] is False and record_id in ids(context)
    context.clock.advance(seconds=59)
    assert restarted.tick()["ran"] is False and record_id in ids(context)
    context.clock.advance(seconds=1)
    assert restarted.tick()["deleted"] == 1 and ids(context) == set()


def test_permanent_cleanup_removes_all_known_children_legacy_reviews_and_trash_without_copying_bodies(context):
    expired = seed(context, record_id="expired", phase="PENDING_CONFIRM", deleted=True)
    kept = seed(context, "2026-10-27", record_id="kept")
    for record_id in (expired, kept):
        children(context, record_id)
    legacy_reviews(context, (expired, kept))
    with context.store.connection(write=True) as connection:
        connection.execute("CREATE TABLE user_notes(handover_id TEXT,note TEXT)")
        connection.execute("INSERT INTO user_notes VALUES(?,'unrelated user data')", (expired,))
    result = context.retention.tick()
    assert result["deleted"] == 1 and ids(context) == {kept}
    saved = database(context)
    assert "private-body-expired" not in json.dumps(saved)
    assert "private-body-kept" in json.dumps(saved)
    assert saved["user_notes"] == [(expired, "unrelated user data")]
    with context.store.connection() as connection:
        for table in ("snapshots", "events", "deliveries", "round_history", "reminder_schedules", "reason_reviews"):
            assert connection.execute("SELECT COUNT(*) FROM " + table + " WHERE handover_id=?", (expired,)).fetchone()[0] == 0
            assert connection.execute("SELECT COUNT(*) FROM " + table + " WHERE handover_id=?", (kept,)).fetchone()[0] == 1
        assert connection.execute("SELECT COUNT(*) FROM reason_review_events WHERE review_id=?", ("review-" + expired,)).fetchone()[0] == 0
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []


@pytest.mark.parametrize("phase,deleted", [("DRAFT", False), ("PENDING_CONFIRM", False), ("REJECTED", False), ("CONFIRMED", True)])
def test_expired_phase_and_recycle_bin_do_not_permanently_protect_history(context, phase, deleted):
    record_id = seed(context, phase=phase, deleted=deleted)
    children(context, record_id, delivery="unknown", reminder="blocked")
    assert context.retention.settings()["eligible_count"] == 1
    assert context.retention.tick()["deleted"] == 1 and ids(context) == set()


def test_inflight_delivery_or_reminder_is_counted_once_skipped_and_retried_next_scan(context):
    protected = {seed(context, record_id=key) for key in ("delivery", "reminder", "both")}
    children(context, "delivery", delivery="sending")
    children(context, "reminder", reminder="sending")
    children(context, "both", delivery="sending", reminder="sending")
    removable = seed(context, record_id="ordinary")
    value = context.retention.settings()
    assert value["eligible_count"] == 1 and value["protected_count"] == 3
    first = context.retention.tick()
    assert first["deleted"] == 1 and first["skipped"] == 3
    assert ids(context) == protected and removable not in ids(context)
    with context.store.connection(write=True) as connection:
        connection.execute("UPDATE deliveries SET status='unknown' WHERE status='sending'")
        connection.execute("UPDATE reminder_schedules SET state='waiting' WHERE state='sending'")
    context.clock.advance(seconds=3599)
    assert context.retention.tick()["ran"] is False
    context.clock.advance(seconds=1)
    second = context.retention.tick()
    assert second["deleted"] == 3 and second["skipped"] == 0 and ids(context) == set()


def test_every_batch_is_bounded_and_refreshes_worker_heartbeat_while_draining_all_expired(context, monkeypatch):
    for index in range(205):
        seed(context, record_id="record-{:03}".format(index))
    batches = []
    original = context.retention._remove_records

    def observe(connection, record_ids):
        batches.append(len(record_ids))
        original(connection, record_ids)
        context.clock.advance(seconds=100)

    monkeypatch.setattr(context.retention, "_remove_records", observe)
    result = context.retention.tick()
    assert batches == [100, 100, 5]
    assert result["deleted"] == 205 and ids(context) == set()
    assert context.retention.settings()["worker"]["status"] == "online"
    assert context.retention.settings()["last_deleted_count"] == 205


def test_delete_rechecks_sending_state_inside_the_same_immediate_transaction(context, monkeypatch):
    record_id = seed(context)
    children(context, record_id)
    original = context.retention._remove_records
    attempted = []

    def observe(connection, record_ids):
        other = sqlite3.connect(str(context.store.path), timeout=0, isolation_level=None)
        try:
            with pytest.raises(sqlite3.OperationalError, match="locked"):
                other.execute("UPDATE deliveries SET status='sending' WHERE handover_id=?", (record_id,))
            attempted.append(True)
        finally:
            other.close()
        original(connection, record_ids)

    monkeypatch.setattr(context.retention, "_remove_records", observe)
    assert context.retention.tick()["deleted"] == 1 and attempted == [True]


def test_cancellation_stops_between_batches_and_next_worker_finishes_remaining_records(context, monkeypatch):
    monkeypatch.setattr("backend.app.retention.BATCH_SIZE", 2)
    for index in range(5):
        seed(context, record_id=str(index))
    stop = Event()
    original = context.retention._remove_records

    def stop_after_batch(connection, record_ids):
        original(connection, record_ids)
        stop.set()

    monkeypatch.setattr(context.retention, "_remove_records", stop_after_batch)
    first = context.retention.tick(should_stop=stop.is_set)
    assert first["status"] == "interrupted" and first["deleted"] == 2 and len(ids(context)) == 3
    assert HistoryRetentionService(context.service, context.clock).tick()["deleted"] == 3
    assert ids(context) == set()


def test_configuration_change_between_batches_stops_old_policy_and_preserves_new_schedule(context, monkeypatch):
    monkeypatch.setattr("backend.app.retention.BATCH_SIZE", 2)
    for index in range(5):
        seed(context, record_id=str(index))
    changed = [False]

    def check_stop():
        if len(ids(context)) == 3 and not changed[0]:
            configure(context, days=3650)
            changed[0] = True
        return False

    result = context.retention.tick(should_stop=check_stop)
    assert result["deleted"] == 2 and result["status"] == "interrupted"
    assert len(ids(context)) == 3
    settings = context.retention.settings()
    assert settings["retention_days"] == 3650
    assert settings["next_due_at"] == (context.clock() + timedelta(seconds=60)).isoformat(timespec="seconds")


def test_unknown_user_foreign_key_rolls_back_batch_instead_of_deleting_user_table(context):
    record_id = seed(context)
    children(context, record_id)
    with context.store.connection(write=True) as connection:
        connection.execute("CREATE TABLE user_reference(handover_id TEXT REFERENCES handovers(id),content TEXT)")
        connection.execute("INSERT INTO user_reference VALUES(?,'unrelated private user data')", (record_id,))
    before = database(context)
    result = context.retention.tick()
    assert result["status"] == "error" and result["deleted"] == 0 and result["message"] == FAILURE_MESSAGE
    after = database(context)
    for table in ("handovers", "snapshots", "events", "deliveries", "round_history", "reminder_schedules", "user_reference"):
        assert after[table] == before[table]
    assert "FOREIGN KEY" not in json.dumps(context.retention.settings())


def test_failed_later_batch_keeps_prior_counts_and_never_leaks_database_error_text(context, monkeypatch):
    monkeypatch.setattr("backend.app.retention.BATCH_SIZE", 2)
    for index in range(5):
        seed(context, record_id=str(index))
    original, calls = context.retention._remove_records, []

    def fail_second(connection, record_ids):
        calls.append(record_ids)
        if len(calls) == 2:
            raise sqlite3.IntegrityError("private-db-record credential location")
        original(connection, record_ids)

    monkeypatch.setattr(context.retention, "_remove_records", fail_second)
    result = context.retention.tick()
    assert result["deleted"] == 2 and result["status"] == "error" and len(ids(context)) == 3
    assert context.retention.settings()["last_deleted_count"] == 2
    assert "private-db-record" not in json.dumps(result) + json.dumps(context.retention.settings())
    monkeypatch.setattr(context.retention, "_remove_records", original)
    context.clock.advance(hours=1)
    assert context.retention.tick()["deleted"] == 3


def test_error_finalization_retains_leader_lock_and_cannot_overwrite_another_worker(context, monkeypatch):
    seed(context)
    entered, release = Event(), Event()
    original_finish = context.retention._finish

    def fail(connection, record_ids):
        raise sqlite3.IntegrityError("private database text")

    def wait_finish(version, **kwargs):
        assert kwargs["failed"] is True
        entered.set()
        assert release.wait(5)
        return original_finish(version, **kwargs)

    monkeypatch.setattr(context.retention, "_remove_records", fail)
    monkeypatch.setattr(context.retention, "_finish", wait_finish)
    other = HistoryRetentionService(context.service, context.clock)
    with ThreadPoolExecutor(max_workers=1) as pool:
        first = pool.submit(context.retention.tick)
        try:
            assert entered.wait(2)
            assert other.tick()["ran"] is False
        finally:
            release.set()
        assert first.result(timeout=5)["status"] == "error"
    assert other.tick()["ran"] is False
    assert context.retention.settings()["last_deleted_count"] == 0
