from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
import json
import sqlite3
from threading import Event

import pytest

from backend.app import domain
from backend.app.config import Settings
from backend.app.errors import DeliveryRejected
from backend.app.integrations.duty import CST
from backend.app.integrations.messaging import SimulatedMessenger
from backend.app.main import create_app
from backend.app.reminders import CLAIM_SECONDS, WORKER_STALE_SECONDS, timestamp
from backend.tests.client import TestClient
from backend.tests.test_handover_api import check_remaining, historical_rejection, PNG, action, create, get, start, submit


class Clock:
    def __init__(self):
        self.value = datetime(2026, 11, 1, 9, 0, tzinfo=CST)

    def __call__(self):
        return self.value

    def advance(self, **kwargs):
        self.value += timedelta(**kwargs)


class Messenger(SimulatedMessenger):
    def __init__(self):
        self.reminders = []
        self.failure = None
        self.started = None
        self.release = None

    def send_text(self, text, **kwargs):
        if ":reminder:" in kwargs["task_id"]:
            self.reminders.append((text, kwargs))
            if self.started:
                self.started.set()
                assert self.release.wait(5)
            if self.failure:
                raise self.failure
        return super().send_text(text, **kwargs)


@pytest.fixture
def context(tmp_path):
    settings = Settings(database=tmp_path / "reminders.sqlite3", environment="test")
    sender, clock = Messenger(), Clock()
    app = create_app(settings, messenger=sender)
    service = app.extensions["handover_service"]
    service.reminders.clock = clock
    with TestClient(app) as client:
        yield client, service, sender, clock, settings


def reminder(client, record):
    response = client.get("/api/handovers/" + record["id"] + "/reminder")
    assert response.status_code == 200, response.text
    return response.json()


def configure(client, *, enabled=True, minutes=15, version=0, status=200, **extra):
    response = client.put("/api/settings/reminders", json={"enabled": enabled, "interval_minutes": minutes, "expected_version": version, **extra})
    assert response.status_code == status, response.text
    return response.json()


def all_checked(client, record):
    return check_remaining(client, record)


def test_default_settings_and_worker_heartbeat_are_honest(context):
    client, service, sender, clock, settings = context
    assert client.get("/api/settings/reminders").json() == {
        "enabled": True, "interval_minutes": 15, "max_reminders": 8, "stop_after_hours": 12,
        "version": 0, "updated_at": None, "escalation_contact": None,
        "worker": {"status": "not_started", "last_seen_at": None},
    }
    assert service.reminders.tick() == {"sent": 0, "blocked": 0}
    assert client.get("/api/settings/reminders").json()["worker"] == {"status": "running", "last_seen_at": timestamp(clock())}
    clock.advance(seconds=WORKER_STALE_SECONDS + 1)
    assert client.get("/api/settings/reminders").json()["worker"]["status"] == "stale"
    assert sender.reminders == []


@pytest.mark.parametrize("field,value", [("interval_minutes", 0), ("interval_minutes", 1441), ("interval_minutes", 1.5),
    ("interval_minutes", True), ("interval_minutes", None), ("interval_minutes", "abc"), ("enabled", None), ("enabled", {}),
    ("unexpected", True), ("robot_url", "https://other.invalid"), ("group_id", "123"), ("expected_version", -1)])
def test_invalid_settings_never_change_saved_configuration(context, field, value):
    client, _, sender, _, _ = context
    body = {"enabled": True, "interval_minutes": 15, "expected_version": 0, field: value}
    response = client.put("/api/settings/reminders", json=body)
    assert response.status_code == 422, response.text
    assert client.get("/api/settings/reminders").json()["version"] == 0
    assert sender.reminders == []


def test_settings_are_separate_persistent_and_use_optimistic_locking(context):
    client, _, sender, _, settings = context
    saved = configure(client, enabled=False, minutes=1440)
    assert saved["interval_minutes"] == 1440 and saved["enabled"] is False and saved["version"] == 1
    configure(client, minutes=5, status=409)
    assert client.get("/api/settings/push").json()["version"] == 0
    with TestClient(create_app(settings, messenger=sender)) as restarted:
        assert restarted.get("/api/settings/reminders").json() == saved
    assert sender.reminders == []


def test_concurrent_settings_edits_have_one_winner(context):
    client, _, sender, _, _ = context
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(lambda minutes: client.put("/api/settings/reminders", json={
            "enabled": True, "interval_minutes": minutes, "expected_version": 0}), (5, 30)))
    assert sorted(response.status_code for response in responses) == [200, 409]
    assert sender.reminders == []


def test_plan_starts_only_after_both_initial_pushes_succeed(context):
    client, service, sender, clock, _ = context
    record = create(client)
    assert reminder(client, record)["state"] == "not_scheduled"
    ready = start(client, record)
    assert reminder(client, ready)["state"] == "not_scheduled"
    brief = action(client, ready, "/deliveries/brief", {"image": PNG})
    clock.advance(minutes=4)
    assert reminder(client, brief)["state"] == "not_scheduled"
    action(client, brief, "/deliveries/notice", {"failure_mode": "notice-failed"}, status=502)
    failed = get(client, brief)
    assert reminder(client, failed)["state"] == "not_scheduled"
    pending = action(client, failed, "/deliveries/notice")
    assert pending["reminder"]["next_due_at"] == timestamp(clock() + timedelta(minutes=15))
    assert pending["reminder"]["state"] == "waiting"
    assert service.reminders.tick()["sent"] == 0
    assert sender.reminders == []


def test_first_reminder_interval_no_catchup_burst_and_no_record_version_bump(context):
    client, service, sender, clock, _ = context
    pending = submit(client, create(client))
    clock.advance(minutes=14, seconds=59)
    assert service.reminders.tick() == {"sent": 0, "blocked": 0}
    clock.advance(seconds=1)
    assert service.reminders.tick() == {"sent": 1, "blocked": 0}
    state = reminder(client, pending)
    assert state["sent_count"] == 1 and state["last_sent_at"] == timestamp(clock())
    assert state["next_due_at"] == timestamp(clock() + timedelta(minutes=15))
    assert get(client, pending)["version"] == pending["version"]
    assert service.reminders.tick()["sent"] == 0
    clock.advance(hours=8)
    assert service.reminders.tick()["sent"] == 1
    assert len(sender.reminders) == 2
    assert reminder(client, pending)["next_due_at"] == timestamp(clock() + timedelta(minutes=15))
    for number, (text, _) in enumerate(sender.reminders, 1):
        assert text.splitlines() == ["【OPS运维团队交接待确认提醒】", "📅 2026年11月1日 · 早上交接",
            "👤 交班人：" + pending["people"]["outgoing"]["name"], "👤 接班人：" + pending["people"]["incoming"]["name"],
            "⏳ 已等待 {} 分钟，接班尚未确认。".format(15 if number == 1 else 495),
            "🔔 第 {} 次自动提醒".format(number), "👉 请接班人进入交接平台完成核对并确认接班。"]
    activity = client.get("/api/handovers/" + pending["id"] + "/activity").json()
    receipts = [row for row in activity["delivery_history"] if row["kind"] == "reminder"]
    assert len(receipts) == 2
    assert all(row["receipt"]["status"] == "simulated" for row in receipts)


def test_reminder_reads_the_pushed_snapshot_without_recollecting_or_changing_the_revision(context, monkeypatch):
    client, service, sender, clock, _ = context
    pending = submit(client, create(client))
    def forbidden(*args, **kwargs):
        pytest.fail("reminders must not recollect data or query a fresh roster")
    monkeypatch.setattr(service.collector, "collect", forbidden)
    monkeypatch.setattr(service.duty_provider, "roster", forbidden)
    clock.advance(minutes=15)
    assert service.reminders.tick()["sent"] == 1
    after = get(client, pending)
    assert after["snapshot"] == pending["snapshot"]
    assert after["revision"] == pending["revision"]
    assert after["version"] == pending["version"]
    assert len(sender.reminders) == 1


def test_interval_change_disable_and_enable_reset_only_waiting_schedule(context):
    client, service, sender, clock, _ = context
    pending = submit(client, create(client))
    clock.advance(minutes=14)
    configure(client, minutes=5)
    assert reminder(client, pending)["next_due_at"] == timestamp(clock() + timedelta(minutes=5))
    clock.advance(minutes=4)
    assert service.reminders.tick()["sent"] == 0
    configure(client, enabled=False, minutes=10, version=1)
    assert reminder(client, pending)["state"] == "disabled"
    assert reminder(client, pending)["next_due_at"] is None
    clock.advance(hours=2)
    assert service.reminders.tick()["sent"] == 0
    configure(client, enabled=True, minutes=10, version=2)
    assert reminder(client, pending)["next_due_at"] == timestamp(clock() + timedelta(minutes=10))
    assert service.reminders.tick()["sent"] == 0
    clock.advance(minutes=10)
    assert service.reminders.tick()["sent"] == 1
    assert len(sender.reminders) == 1


def test_disabled_at_handover_still_retains_a_plan_for_later_enable(context):
    client, service, _, clock, _ = context
    configure(client, enabled=False)
    pending = submit(client, create(client))
    assert reminder(client, pending)["state"] == "disabled"
    clock.advance(hours=1)
    configure(client, enabled=True, version=1)
    assert reminder(client, pending)["next_due_at"] == timestamp(clock() + timedelta(minutes=15))
    assert service.reminders.tick()["sent"] == 0


def test_reminder_uses_frozen_initial_notice_target_and_recipient(context, monkeypatch):
    client, service, sender, clock, _ = context
    pending = submit(client, create(client))
    original_group = pending["deliveries"]["notice"]["group_id"]
    with service.store.connection() as connection:
        frozen = json.loads(connection.execute("SELECT recipients FROM reminder_schedules").fetchone()[0])
    result = client.put("/api/settings/push", json={"group_id": "999", "expected_version": 0})
    assert result.status_code == 200
    monkeypatch.setattr(domain, "notification_recipients", lambda record: [{"mobilePhone": "changed-after-submit"}])
    clock.advance(minutes=15)
    assert service.reminders.tick()["sent"] == 1
    _, fields = sender.reminders[0]
    assert fields["group_id"] == original_group
    assert fields["recipients"] == frozen


def test_pending_plan_survives_application_restart_without_backfilling_legacy_records(context):
    client, service, sender, clock, settings = context
    pending = submit(client, create(client))
    legacy = submit(client, create(client))
    with service.store.connection(write=True) as connection:
        connection.execute("DELETE FROM reminder_schedules WHERE handover_id=?", (legacy["id"],))
    restarted = create_app(settings, messenger=sender)
    second = restarted.extensions["handover_service"].reminders
    second.clock = clock
    clock.advance(minutes=15)
    assert second.tick()["sent"] == 1
    assert reminder(client, pending)["sent_count"] == 1
    assert reminder(client, legacy)["state"] == "not_scheduled"
    assert len(sender.reminders) == 1


@pytest.mark.parametrize("transition", ["confirm", "reject", "recollect"])
def test_end_of_round_stops_reminders_and_preserves_closure_send(context, transition):
    client, service, sender, clock, _ = context
    pending = submit(client, create(client))
    if transition == "confirm":
        pending = all_checked(client, pending)
        ended = action(client, pending, "/confirm")
        assert reminder(client, ended)["state"] == "stopped"
        closed = action(client, ended, "/deliveries/notice")
        assert closed["deliveries"]["notice"]["status"] == "success"
    elif transition == "reject":
        ended = historical_rejection(client, pending, "请补充")
        assert reminder(client, ended)["state"] == "stopped"
    else:
        ended = action(client, pending, "/recollect")
        assert reminder(client, ended)["state"] == "not_scheduled"
    clock.advance(hours=3)
    assert service.reminders.tick()["sent"] == 0
    assert sender.reminders == []


def test_resubmission_has_new_round_timer_and_new_reminder_identity(context):
    client, service, sender, clock, _ = context
    pending = submit(client, create(client))
    clock.advance(minutes=15)
    service.reminders.tick()
    first_task = sender.reminders[0][1]["task_id"]
    rejected = historical_rejection(client, pending, "请补充")
    clock.advance(minutes=7)
    second = submit(client, rejected)
    assert second["round"] == 2
    assert reminder(client, second)["sent_count"] == 0
    assert service.reminders.tick()["sent"] == 0
    clock.advance(minutes=15)
    assert service.reminders.tick()["sent"] == 1
    assert sender.reminders[1][1]["task_id"] != first_task
    assert reminder(client, second)["sent_count"] == 1
    assert sender.reminders[1][0] == sender.reminders[0][0]


def test_two_workers_claim_once_and_confirmation_waits_for_the_inflight_attempt(context):
    client, service, sender, clock, settings = context
    pending = all_checked(client, submit(client, create(client)))
    sender.started, sender.release = Event(), Event()
    second = create_app(settings, messenger=sender).extensions["handover_service"].reminders
    second.clock = clock
    clock.advance(minutes=15)
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(service.reminders.tick)
        try:
            assert sender.started.wait(5)
            assert second.tick() == {"sent": 0, "blocked": 0}
            error = action(client, pending, "/confirm", status=409)
            assert error["error"]["code"] == "DELIVERY_IN_PROGRESS"
        finally:
            sender.release.set()
        assert future.result() == {"sent": 1, "blocked": 0}
    assert len(sender.reminders) == 1
    assert get(client, pending)["version"] == pending["version"]
    confirmed = action(client, pending, "/confirm")
    assert reminder(client, confirmed)["state"] == "stopped"


def test_long_batch_refreshes_worker_heartbeat_after_each_request(context, monkeypatch):
    client, service, sender, clock, _ = context
    submit(client, create(client))
    submit(client, create(client))
    original_send = sender.send_text
    def delayed_send(text, **kwargs):
        result = original_send(text, **kwargs)
        if ":reminder:" in kwargs["task_id"]:
            clock.advance(seconds=75)
        return result
    monkeypatch.setattr(sender, "send_text", delayed_send)
    clock.advance(minutes=15)
    assert service.reminders.tick() == {"sent": 2, "blocked": 0}
    worker = client.get("/api/settings/reminders").json()["worker"]
    assert worker == {"status": "running", "last_seen_at": timestamp(clock())}


@pytest.mark.parametrize("failure,status", [(TimeoutError("private upstream details"), "unknown"), (DeliveryRejected("测试未发送"), "failed")])
def test_failed_or_unknown_reminder_blocks_future_attempts_but_not_handover_confirmation(context, failure, status):
    client, service, sender, clock, _ = context
    pending = all_checked(client, submit(client, create(client)))
    sender.failure = failure
    clock.advance(minutes=15)
    assert service.reminders.tick() == {"sent": 0, "blocked": 1}
    state = reminder(client, pending)
    assert state["state"] == "blocked" and state["next_due_at"] is None
    assert "private" not in state["error"]
    configure(client, enabled=False)
    configure(client, enabled=True, version=1)
    clock.advance(hours=2)
    assert service.reminders.tick()["sent"] == 0
    assert len(sender.reminders) == 1
    activity = client.get("/api/handovers/" + pending["id"] + "/activity").json()
    delivery = next(row for row in activity["delivery_history"] if row["kind"] == "reminder")
    assert delivery["status"] == status
    confirmed = action(client, pending, "/confirm")
    assert reminder(client, confirmed)["state"] == "stopped"
    action(client, confirmed, "/deliveries/notice")


def test_abandoned_reminder_lease_recovers_to_unknown_without_locking_confirmation_forever(context):
    client, service, sender, clock, _ = context
    pending = all_checked(client, submit(client, create(client)))
    clock.advance(minutes=15)
    task = service.reminders._claim(pending["id"], pending["revision"], pending["round"])
    assert task
    clock.advance(seconds=CLAIM_SECONDS + 1)
    assert reminder(client, pending)["state"] == "blocked"
    confirmed = action(client, pending, "/confirm")
    assert reminder(client, confirmed)["state"] == "stopped"
    assert service.reminders._deliver(task) == "blocked"
    assert sender.reminders == []
    activity = client.get("/api/handovers/" + pending["id"] + "/activity").json()
    assert next(row for row in activity["delivery_history"] if row["kind"] == "reminder")["status"] == "unknown"


def test_worker_recovers_abandoned_manual_delivery_even_without_web_restart(context):
    client, service, _, clock, _ = context
    ready = start(client, create(client))
    ready = action(client, ready, "/deliveries/brief", {"image": PNG})
    with service.store.connection(write=True) as connection:
        connection.execute("UPDATE deliveries SET status='sending',receipt=NULL WHERE kind='brief'")
    clock.advance(hours=1)
    assert service.reminders.tick()["sent"] == 0
    assert get(client, ready)["deliveries"]["brief"]["status"] == "unknown"


def test_recollect_precheck_recovers_expired_reminder_atomically(context):
    client, service, _, clock, _ = context
    pending = submit(client, create(client))
    clock.advance(minutes=15)
    task = service.reminders._claim(pending["id"], pending["revision"], pending["round"])
    clock.advance(seconds=CLAIM_SECONDS + 1)
    with service.store.connection(write=True) as connection:
        connection.execute("CREATE TRIGGER test_recovery_abort BEFORE UPDATE ON reminder_schedules "
                           "WHEN NEW.state='blocked' BEGIN SELECT RAISE(ABORT,'test recovery interrupted'); END")
    failed = action(client, pending, "/recollect", status=500)
    assert failed["error"]["code"] == "BACKEND_ERROR"
    with service.store.connection(write=True) as connection:
        assert connection.execute("SELECT status FROM deliveries WHERE task_id=?", (task["task_id"],)).fetchone()[0] == "sending"
        assert connection.execute("SELECT state FROM reminder_schedules WHERE task_id=?", (task["task_id"],)).fetchone()[0] == "sending"
        connection.execute("DROP TRIGGER test_recovery_abort")
    updated = action(client, pending, "/recollect")
    assert updated["revision"] == pending["revision"] + 1
    with service.store.connection() as connection:
        assert connection.execute("SELECT status FROM deliveries WHERE task_id=?", (task["task_id"],)).fetchone()[0] == "unknown"
        assert connection.execute("SELECT state FROM reminder_schedules WHERE task_id=?", (task["task_id"],)).fetchone()[0] == "stopped"


CONTACT = {"name": "测试协同人", "mobilePhone": "15500000099"}


def test_contact_configuration_survives_restart_omitted_field_and_explicit_clear(context):
    client, _, sender, _, settings = context
    saved = configure(client, escalation_contact={"name": " 测试协同人 ", "mobilePhone": " 15500000099 "})
    assert saved["escalation_contact"] == CONTACT
    # 已打开的旧页面只提交间隔时，不清除新配置。
    saved = configure(client, minutes=30, version=1)
    assert saved["escalation_contact"] == CONTACT
    with TestClient(create_app(settings, messenger=sender)) as restarted:
        assert restarted.get("/api/settings/reminders").json() == saved
        assert configure(restarted, minutes=30, version=2, escalation_contact=None)["escalation_contact"] is None
    assert sender.reminders == []


@pytest.mark.parametrize("contact", [True, [], "person", {}, {"name": "某人"}, {"mobilePhone": "123"},
    {"name": "某人", "mobilePhone": "@all"}, {"name": "某人", "mobilePhone": 123},
    {"name": "某人", "mobilePhone": "１２３"}, {"name": "某人", "mobilePhone": "123 456"},
    {"name": "某人\n其他消息", "mobilePhone": "123"}, {"name": "", "mobilePhone": "123"},
    {"name": "某人", "mobilePhone": "123", "group_id": "456"}])
def test_invalid_contact_cannot_replace_saved_settings(context, contact):
    client, _, sender, _, _ = context
    saved = configure(client, escalation_contact=CONTACT)
    configure(client, version=1, escalation_contact=contact, status=422)
    assert client.get("/api/settings/reminders").json() == saved
    assert sender.reminders == []


def test_second_and_later_reminders_add_contact_but_first_notice_and_reminder_do_not(context):
    client, service, sender, clock, _ = context
    configure(client, escalation_contact=CONTACT)
    pending = submit(client, create(client, handover="evening"))
    original_recipients = [{"mobilePhone": person["mobilePhone"]} for person in domain.notification_recipients(pending)]
    assert CONTACT["mobilePhone"] not in [person["mobilePhone"] for person in original_recipients]
    assert CONTACT["name"] not in pending["notice"]
    for number in (1, 2, 3, 4):
        clock.advance(minutes=15)
        assert service.reminders.tick() == {"sent": 1, "blocked": 0}
        text, fields = sender.reminders[-1]
        expected = ["【OPS运维团队交接待确认提醒】", "📅 2026年11月1日 · 晚上交接",
                    "👤 交班人：" + pending["people"]["outgoing"]["name"],
                    "👤 接班人：" + pending["people"]["incoming"]["name"],
                    "⏳ 已等待 {} 分钟，接班尚未确认。".format(number * 15),
                    "🔔 第 {} 次自动提醒".format(number)]
        assert text.splitlines() == expected + ["👉 请接班人进入交接平台完成核对并确认接班。"]
        assert fields["recipients"] == original_recipients + ([{"mobilePhone": CONTACT["mobilePhone"]}] if number >= 2 else [])
        assert fields["group_id"] == pending["deliveries"]["notice"]["group_id"]
        assert reminder(client, pending)["sent_count"] == number
    assert reminder(client, pending)["escalation_contact_name"] == CONTACT["name"]
    assert "mobilePhone" not in reminder(client, pending)


def test_contact_equal_to_receiver_is_mentioned_once(context):
    client, service, sender, clock, _ = context
    pending = submit(client, create(client))
    mobile = domain.notification_recipients(pending)[0]["mobilePhone"]
    configure(client, escalation_contact={"name": "兼任协同人", "mobilePhone": mobile})
    for _ in range(2):
        clock.advance(minutes=15)
        assert service.reminders.tick()["sent"] == 1
    assert sender.reminders[-1][1]["recipients"] == [{"mobilePhone": mobile}]


def test_contact_change_keeps_timer_and_count_and_does_not_change_claimed_recipients(context):
    client, service, sender, clock, _ = context
    pending = submit(client, create(client))
    clock.advance(minutes=15)
    assert service.reminders.tick()["sent"] == 1
    expected_due = reminder(client, pending)["next_due_at"]
    clock.advance(minutes=4)
    configure(client, escalation_contact=CONTACT)
    assert reminder(client, pending)["next_due_at"] == expected_due
    assert reminder(client, pending)["sent_count"] == 1
    clock.advance(minutes=11)
    claimed = service.reminders._claim(pending["id"], pending["revision"], pending["round"])
    replacement = {"name": "后续协同人", "mobilePhone": "15500000088"}
    configure(client, version=1, escalation_contact=replacement)
    assert service.reminders._deliver(claimed) == "sent"
    assert sender.reminders[-1][1]["recipients"][-1]["mobilePhone"] == CONTACT["mobilePhone"]
    clock.advance(minutes=15)
    assert service.reminders.tick()["sent"] == 1
    assert sender.reminders[-1][1]["recipients"][-1]["mobilePhone"] == replacement["mobilePhone"]
    assert "第 3 次自动提醒" in sender.reminders[-1][0]


def test_contact_escalation_restarts_at_one_after_a_new_handover_round(context):
    client, service, sender, clock, _ = context
    configure(client, escalation_contact=CONTACT)
    pending = submit(client, create(client))
    for _ in range(2):
        clock.advance(minutes=15)
        service.reminders.tick()
    assert {"mobilePhone": CONTACT["mobilePhone"]} in sender.reminders[-1][1]["recipients"]
    pending = submit(client, historical_rejection(client, pending, "请补充"))
    clock.advance(minutes=15)
    assert service.reminders.tick()["sent"] == 1
    assert "第 1 次自动提醒" in sender.reminders[-1][0]
    assert {"mobilePhone": CONTACT["mobilePhone"]} not in sender.reminders[-1][1]["recipients"]
    confirmed = action(client, all_checked(client, pending), "/confirm")
    clock.advance(minutes=30)
    assert service.reminders.tick()["sent"] == 0
    assert reminder(client, confirmed)["state"] == "stopped"


def test_old_reminder_settings_table_is_extended_without_resetting_saved_values(tmp_path):
    database = tmp_path / "legacy-reminders.sqlite3"
    with sqlite3.connect(database) as connection:
        connection.execute("CREATE TABLE reminder_settings (id INTEGER PRIMARY KEY CHECK(id=1), enabled INTEGER NOT NULL, "
                           "interval_minutes INTEGER NOT NULL, version INTEGER NOT NULL, updated_at TEXT NOT NULL)")
        connection.execute("INSERT INTO reminder_settings VALUES(1,0,30,7,'2026-11-01T09:00:00+08:00')")
    settings = Settings(database=database, environment="test")
    for _ in range(2):
        with TestClient(create_app(settings)) as client:
            saved = client.get("/api/settings/reminders").json()
            assert (saved["enabled"], saved["interval_minutes"], saved["version"]) == (False, 30, 7)
            assert saved["updated_at"] == "2026-11-01T09:00:00+08:00"
            assert saved["escalation_contact"] is None
