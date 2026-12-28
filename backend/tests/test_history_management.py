from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
import sqlite3
from threading import Event
from unittest.mock import Mock
from uuid import uuid4

import pytest

from backend.app.config import Settings
from backend.app.errors import DomainError
from backend.app.integrations.duty import CST
from backend.app.main import create_app
from backend.app.reminders import timestamp
from backend.app.store import Store
from backend.tests.client import TestClient
from backend.tests.test_handover_api import historical_rejection, action, create, get, production_app, submit
from backend.tests.test_reminders import Clock, Messenger


@pytest.fixture
def context(tmp_path):
    settings = Settings(database=tmp_path / "history.sqlite3", environment="test")
    sender, clock = Messenger(), Clock()
    app = create_app(settings, messenger=sender)
    service = app.extensions["handover_service"]
    service.reminders.clock = clock
    with TestClient(app) as client:
        yield client, service, sender, clock, settings


def manage(client, records, operation="trash", status=200):
    response = client.post("/api/handovers/manage", json={"action": operation, "records": [
        {"id": record["id"], "expected_version": record["version"]} for record in records]})
    assert response.status_code == status, response.text
    return response.json()


def trash(client):
    response = client.get("/api/handovers", params={"deleted": "true"})
    assert response.status_code == 200, response.text
    return response.json()


@pytest.mark.parametrize("mode", ["demo", "production"])
def test_management_available_without_test_tools_and_survives_restart(tmp_path, mode, monkeypatch):
    settings = Settings(database=tmp_path / "history.sqlite3", runtime_mode=mode, environment="production")
    build = production_app if mode == "production" else create_app
    app = build(settings)
    service = app.extensions["handover_service"]
    with TestClient(app) as client:
        record = create(client, scenario="sample")
        assert client.get("/api/health").json()["test_tools_enabled"] is False
        before = client.get("/api/handovers").json()[0]
        assert before["can_delete"] is True and before["delete_reason"] == "" and before["deleted_at"] is None
        never = Mock(side_effect=AssertionError("history management cannot send or collect"))
        monkeypatch.setattr(service, "collect", never)
        monkeypatch.setattr(service.messenger, "send_text", never)
        monkeypatch.setattr(service.messenger, "send_image", never)
        assert manage(client, [record]) == {"action": "trash", "affected_ids": [record["id"]]}
        assert client.get("/api/handovers").json() == []
        saved = trash(client)[0]
        assert saved["version"] == record["version"] + 1 and saved["deleted_at"]
        assert saved["can_delete"] is False
        never.assert_not_called()
    with TestClient(build(settings)) as restarted:
        assert trash(restarted) == [saved]
        assert restarted.get("/api/handovers").json() == []
        assert manage(restarted, [saved], "restore") == {"action": "restore", "affected_ids": [record["id"]]}
        restored = get(restarted, record)
        assert restored["version"] == record["version"] + 2 and restored["deleted_at"] is None
        assert restored["snapshot"] == record["snapshot"]
        assert restored["revision"] == record["revision"]
        assert restored["phase"] == record["phase"]
        assert trash(restarted) == []
        assert len(restored["events"]) == len(record["events"]) + 2


@pytest.mark.parametrize("failure", ["stale", "missing", "already_trashed", "protected"])
def test_trash_batch_is_atomic(context, failure):
    client, service, _, _, _ = context
    first, second = create(client), create(client)
    if failure == "stale":
        second["version"] += 1
    elif failure == "missing":
        second["id"] = str(uuid4())
    elif failure == "already_trashed":
        manage(client, [second])
        second = trash(client)[0]
    else:
        second = service.open_current(datetime.now(CST).date(), "morning")
    with service.store.connection() as connection:
        before = [tuple(row) for row in connection.execute("SELECT id,version,deleted_at,body FROM handovers ORDER BY id")]
        events = connection.execute("SELECT COUNT(*) FROM events").fetchone()[0]
    manage(client, [first, second], status=404 if failure == "missing" else 409)
    with service.store.connection() as connection:
        assert before == [tuple(row) for row in connection.execute("SELECT id,version,deleted_at,body FROM handovers ORDER BY id")]
        assert events == connection.execute("SELECT COUNT(*) FROM events").fetchone()[0]


def test_restore_batch_is_atomic_and_checks_latest_versions(context):
    client, _, _, _, _ = context
    first, second = create(client), create(client)
    manage(client, [first, second])
    deleted = trash(client)
    stale = {**deleted[1], "version": deleted[1]["version"] - 1}
    assert manage(client, [deleted[0], stale], "restore", 409)["error"]["code"] == "STALE_VERSION"
    assert trash(client) == deleted
    active = create(client)
    assert manage(client, [deleted[0], active], "restore", 409)["error"]["code"] == "RECORD_NOT_IN_TRASH"
    assert trash(client) == deleted
    manage(client, deleted, "restore")
    assert trash(client) == []
    assert len(client.get("/api/handovers").json()) == 3


@pytest.mark.parametrize("invalid_case", ["empty", "too_many", "duplicate", "bad_id", "bad_version", "bool_version",
    "zero_version", "bad_action", "extra_field", "extra_record_field", "missing_records", "not_object"])
def test_management_validation_has_no_side_effects(context, invalid_case):
    client, _, _, _, _ = context
    record = create(client)
    selection = {"id": record["id"], "expected_version": record["version"]}
    payload = {"action": "trash", "records": [selection]}
    if invalid_case == "empty":
        payload["records"] = []
    elif invalid_case == "too_many":
        payload["records"] = [{"id": str(uuid4()), "expected_version": 1} for _ in range(101)]
    elif invalid_case == "duplicate":
        payload["records"].append({**selection, "id": selection["id"].upper()})
    elif invalid_case == "bad_id":
        selection["id"] = "bad-id"
    elif invalid_case in ("bad_version", "bool_version", "zero_version"):
        selection["expected_version"] = {"bad_version": 1.5, "bool_version": True, "zero_version": 0}[invalid_case]
    elif invalid_case == "bad_action":
        payload["action"] = "delete"
    elif invalid_case == "extra_field":
        payload["permanent"] = True
    elif invalid_case == "extra_record_field":
        selection["deleted_at"] = "now"
    elif invalid_case == "missing_records":
        del payload["records"]
    else:
        payload = []
    response = client.post("/api/handovers/manage", json=payload)
    assert response.status_code == 422, response.text
    assert get(client, record)["version"] == record["version"]
    assert trash(client) == []


def test_deleted_query_is_validated_and_date_filters_apply(context):
    client, _, _, _, _ = context
    first = create(client, day="2026-11-01", handover="morning")
    second = create(client, day="2026-11-02", handover="evening")
    manage(client, [first, second])
    rows = client.get("/api/handovers", params={"deleted": "true", "handover_date": "2026-11-02", "handover": "evening"}).json()
    assert [row["id"] for row in rows] == [second["id"]]
    assert client.get("/api/handovers?deleted=false").json() == []
    assert client.get("/api/handovers?deleted=maybe").status_code == 422


def test_current_and_future_regular_records_protected_but_old_and_independent_allowed(context):
    client, service, _, _, _ = context
    today = datetime.now(CST).date()
    current = service.open_current(today, "morning")
    future = service.open_current(today + timedelta(days=1), "evening")
    old = service.open_current(today - timedelta(days=1), "morning")
    independent = create(client, day=today.isoformat())
    rows = {row["id"]: row for row in client.get("/api/handovers").json()}
    for record in (current, future):
        assert rows[record["id"]]["can_delete"] is False
        assert rows[record["id"]]["delete_reason"]
        assert manage(client, [record], status=409)["error"]["code"] == "CURRENT_HANDOVER_PROTECTED"
    for record in (old, independent):
        assert rows[record["id"]]["can_delete"] is True
    manage(client, [old, independent])
    assert {row["id"] for row in trash(client)} == {old["id"], independent["id"]}


@pytest.mark.parametrize("status", ["sending", "unknown"])
@pytest.mark.parametrize("kind", ["brief", "notice", "reminder"])
def test_any_unsettled_delivery_blocks_trash_even_when_from_an_old_revision(context, status, kind):
    client, service, _, _, _ = context
    record = create(client)
    updated = action(client, record, "/recollect")
    with service.store.connection(write=True) as connection:
        connection.execute("INSERT INTO deliveries(task_id,handover_id,revision,stage,kind,status,content,content_hash,created_at,updated_at) "
                           "VALUES(?,?,1,'old',?,?,'message','hash',?,?)",
                           (str(uuid4()), record["id"], kind, status, record["created_at"], record["updated_at"]))
    row = client.get("/api/handovers").json()[0]
    assert row["can_delete"] is False and row["delete_reason"]
    manage(client, [updated], status=409)
    assert get(client, updated)["version"] == updated["version"]
    assert trash(client) == []


def test_trashed_record_is_hidden_from_all_regular_reads_and_writes(context):
    client, service, _, _, _ = context
    pending = submit(client, create(client))
    manage(client, [pending])
    base = "/api/handovers/" + pending["id"]
    for suffix in ("", "/summary", "/reminder", "/activity", "/items?revision=1", "/rounds/1", "/versions/1", "/image"):
        response = client.get(base + suffix)
        assert response.status_code == 404, (suffix, response.text)
    for suffix in ("/recollect", "/submit", "/confirm", "/deliveries/notice", "/deliveries/brief"):
        response = client.post(base + suffix, json={"expected_version": pending["version"] + 1})
        assert response.status_code == 404, (suffix, response.text)
    assert client.patch(base, json={"expected_version": pending["version"] + 1}).status_code == 404
    with service.store.connection() as connection:
        with pytest.raises(DomainError) as error:
            service.store.get(connection, pending["id"])
        assert error.value.code == "NOT_FOUND"
        assert service.store.get(connection, pending["id"], include_deleted=True)["deleted_at"]


@pytest.mark.parametrize("regular", [False, True])
def test_trashed_creation_key_is_preserved_and_never_recollects(context, regular, monkeypatch):
    client, service, _, _, _ = context
    day = datetime.now(CST).date() - timedelta(days=1)
    request_id = str(uuid4())
    record = service.open_current(day, "morning") if regular else create(client, request_id=request_id, day=day.isoformat())
    manage(client, [record])
    never = Mock(side_effect=AssertionError("must reject the existing key before collection"))
    monkeypatch.setattr(service, "collect", never)
    if regular:
        with pytest.raises(DomainError) as error:
            service.open_current(day, "morning")
        assert error.value.code == "RECORD_IN_TRASH"
    else:
        response = client.post("/api/handovers", json={"request_id": request_id, **record["creation"]})
        assert response.status_code == 409 and response.json()["error"]["code"] == "RECORD_IN_TRASH"
    never.assert_not_called()
    assert [row["id"] for row in trash(client)] == [record["id"]]
    manage(client, trash(client), "restore")
    if regular:
        assert service.open_current(day, "morning")["id"] == record["id"]
    else:
        response = client.post("/api/handovers", json={"request_id": request_id, **record["creation"]})
        assert response.status_code == 201 and response.json()["id"] == record["id"]
    never.assert_not_called()


def test_trash_stops_all_reminder_rounds_and_restore_retains_history_without_sending(context):
    client, service, sender, clock, settings = context
    pending = submit(client, create(client))
    rejected = historical_rejection(client, pending, "补充内容")
    pending = submit(client, rejected)
    clock.advance(minutes=15)
    assert service.reminders.tick()["sent"] == 1
    before = get(client, pending)
    with service.store.connection(write=True) as connection:
        # A legacy waiting plan must also be stopped, not only the current round.
        connection.execute("UPDATE reminder_schedules SET state='waiting' WHERE handover_id=?", (pending["id"],))
    manage(client, [before])
    with service.store.connection() as connection:
        plans = [dict(row) for row in connection.execute("SELECT * FROM reminder_schedules WHERE handover_id=?", (pending["id"],))]
        assert len(plans) == 2
        assert all(row["state"] == "stopped" and row["next_due_at"] is None for row in plans)
    clock.advance(hours=1)
    assert service.reminders.tick() == {"sent": 0, "blocked": 0}
    manage(client, trash(client), "restore")
    after = get(client, before)
    assert after["delivery_history"] == before["delivery_history"]
    assert after["round_history"] == before["round_history"]
    assert after["snapshot"] == before["snapshot"]
    assert after["versions"] == before["versions"]
    assert after["reminder"]["state"] == "stopped"
    restarted = create_app(settings, messenger=sender).extensions["handover_service"]
    restarted.reminders.clock = clock
    assert restarted.reminders.tick() == {"sent": 0, "blocked": 0}
    assert len(sender.reminders) == 1


def test_reminder_claim_that_wins_blocks_trash_until_receipt_saved(context):
    client, service, sender, clock, _ = context
    pending = submit(client, create(client))
    sender.started, sender.release = Event(), Event()
    clock.advance(minutes=15)
    with ThreadPoolExecutor(max_workers=1) as pool:
        running = pool.submit(service.reminders.tick)
        assert sender.started.wait(5)
        try:
            assert manage(client, [pending], status=409)["error"]["code"] == "DELIVERY_IN_PROGRESS"
            assert trash(client) == []
        finally:
            sender.release.set()
        assert running.result(timeout=5) == {"sent": 1, "blocked": 0}
    manage(client, [pending])
    assert len(sender.reminders) == 1


def test_trash_that_wins_prevents_stale_worker_scan_from_claiming(context):
    client, service, sender, clock, _ = context
    pending = submit(client, create(client))
    clock.advance(minutes=15)
    with service.store.connection() as connection:
        due = dict(connection.execute("SELECT handover_id,revision,round FROM reminder_schedules WHERE next_due_at<=?", (timestamp(clock()),)).fetchone())
    manage(client, [pending])
    assert service.reminders._claim(due["handover_id"], due["revision"], due["round"]) is None
    assert service.reminders.tick() == {"sent": 0, "blocked": 0}
    assert sender.reminders == []


def test_two_concurrent_trash_requests_have_one_winner(context):
    client, _, _, _, _ = context
    record = create(client)
    payload = {"action": "trash", "records": [{"id": record["id"], "expected_version": record["version"]}]}
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(lambda _: client.post("/api/handovers/manage", json=payload), range(2)))
    assert sorted(response.status_code for response in responses) == [200, 409]
    assert trash(client)[0]["version"] == record["version"] + 1


def test_version_four_migration_preserves_existing_data_and_is_repeatable(tmp_path):
    database = tmp_path / "legacy.sqlite3"
    settings = Settings(database=database, environment="test")
    app = create_app(settings)
    with TestClient(app) as client:
        pending = submit(client, create(client))
    service = app.extensions["handover_service"]
    with service.store.connection() as connection:
        originals = {table: [tuple(row) for row in connection.execute("SELECT * FROM " + table)]
                     for table in ("snapshots", "events", "deliveries", "reminder_schedules")}
    # SQLite 3.24 has no DROP COLUMN; rebuild only this fixture table without deleted_at.
    with sqlite3.connect(database) as connection:
        connection.execute("CREATE TABLE old_handovers (id TEXT PRIMARY KEY,request_id TEXT NOT NULL UNIQUE,"
                           "handover_date TEXT NOT NULL,handover TEXT NOT NULL,phase TEXT NOT NULL,revision INTEGER NOT NULL,"
                           "version INTEGER NOT NULL,created_at TEXT NOT NULL,updated_at TEXT NOT NULL,body TEXT NOT NULL)")
        connection.execute("INSERT INTO old_handovers SELECT id,request_id,handover_date,handover,phase,revision,version,created_at,updated_at,body FROM handovers")
        connection.execute("DROP TABLE handovers")
        connection.execute("ALTER TABLE old_handovers RENAME TO handovers")
        connection.execute("PRAGMA user_version=4")
    store = Store(database)
    store.initialize()
    store.initialize()
    with store.connection() as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 6
        assert [row["name"] for row in connection.execute("PRAGMA table_info(handovers)")].count("deleted_at") == 1
        assert store.get(connection, pending["id"])["version"] == pending["version"]
        assert store.get(connection, pending["id"])["deleted_at"] is None
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
        for table, rows in originals.items():
            assert rows == [tuple(row) for row in connection.execute("SELECT * FROM " + table)]
    with TestClient(create_app(settings)) as client:
        manage(client, [pending])
        manage(client, trash(client), "restore")
        assert get(client, pending)["snapshot"] == pending["snapshot"]
