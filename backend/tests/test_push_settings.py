from concurrent.futures import ThreadPoolExecutor
import json
import sqlite3
from threading import Event

import pytest
from backend.tests.client import TestClient

from backend.app.config import Settings
from backend.app.integrations.messaging import SimulatedMessenger, WeComMessenger
from backend.app.main import create_app
from backend.tests.test_handover_api import PNG, action, get, production_app, start
from backend.tests.test_messaging import Session


def remove_target_column_for_legacy_fixture(connection):
    # SQLite 3.24 尚无 DROP COLUMN；保留原约束、索引与记录，重建真实旧库形状。
    schema = connection.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='deliveries'").fetchone()[0]
    indexes = [row[0] for row in connection.execute("SELECT sql FROM sqlite_master WHERE type='index' AND tbl_name='deliveries' AND sql IS NOT NULL")]
    columns = [row[1] for row in connection.execute("PRAGMA table_info(deliveries)") if row[1] != "group_id"]
    assert "group_id TEXT," in schema
    connection.execute("ALTER TABLE deliveries RENAME TO deliveries_with_target")
    connection.execute(schema.replace("group_id TEXT,", ""))
    names = ",".join('"' + column + '"' for column in columns)
    connection.execute("INSERT INTO deliveries (" + names + ") SELECT " + names + " FROM deliveries_with_target ORDER BY rowid")
    connection.execute("DROP TABLE deliveries_with_target")
    for index in indexes:
        connection.execute(index)


def save_group(client, group, version=0):
    response = client.put("/api/settings/push", json={"group_id": group, "expected_version": version})
    assert response.status_code == 200, response.text
    return response.json()


@pytest.mark.parametrize("mode,group,expected,source", [
    ("simulated", "", "100000000000000001", "default"),
    ("simulated", "100000000000000002", "100000000000000002", "environment"),
    ("wecom", "", "", "unconfigured"),
    ("wecom", "100000000000000002", "100000000000000002", "environment"),
])
def test_settings_inherit_existing_configuration(tmp_path, mode, group, expected, source):
    settings = Settings(database=tmp_path / "ops.sqlite3", runtime_mode="demo" if mode == "simulated" else "production", robot_group_id=group)
    with TestClient(create_app(settings)) as client:
        actual = client.get("/api/settings/push").json()
        assert actual == {"group_id": expected, "source": source, "version": 0, "updated_at": None,
                          "push_mode": "simulated" if mode == "simulated" else "wecom-unconfigured"}
        assert client.get("/api/options").json()["push_group"] == expected
        assert client.get("/api/health").json()["push_group"] == expected


def test_save_is_persistent_and_updates_defaults_without_sending(tmp_path):
    class NoSend(SimulatedMessenger):
        def send_text(self, *args, **kwargs):
            pytest.fail("saving configuration must not send")

        def send_image(self, *args, **kwargs):
            pytest.fail("saving configuration must not send")

    database = tmp_path / "ops.sqlite3"
    with TestClient(create_app(Settings(database=database, robot_group_id="100000000000000003"), messenger=NoSend())) as client:
        saved = save_group(client, "  000123456789012345678901  ")
        assert saved["group_id"] == "000123456789012345678901"
        assert saved["source"] == "saved" and saved["version"] == 1
        assert saved["updated_at"]
        assert saved["push_mode"] == "simulated"
        assert client.get("/api/options").json()["push_group"] == "000123456789012345678901"
        assert client.get("/api/health").json()["push_group"] == "000123456789012345678901"
        assert client.get("/api/handovers").json() == []
    with TestClient(create_app(Settings(database=database, robot_group_id="100000000000000004"))) as client:
        assert client.get("/api/settings/push").json() == saved


@pytest.mark.parametrize("group", ["", "   ", "1" * 201, "group", "123abc", "１２３", "١٢٣", "+123", "1e10", "12.3", "123 456", "12\t34", "12\x00", 123, 9007199254740993, 12.5, True, None])
def test_invalid_group_does_not_change_settings(tmp_path, group):
    with TestClient(create_app(Settings(database=tmp_path / "ops.sqlite3"))) as client:
        response = client.put("/api/settings/push", json={"group_id": group, "expected_version": 0})
        assert response.status_code == 422
        assert client.get("/api/settings/push").json()["version"] == 0


def test_settings_endpoint_cannot_modify_gateway_or_mode(tmp_path):
    with TestClient(create_app(Settings(database=tmp_path / "ops.sqlite3"))) as client:
        for key in ("push_mode", "robot_url", "robot_response_verifier"):
            response = client.put("/api/settings/push", json={"group_id": "100000000000000020", "expected_version": 0, key: "changed"})
            assert response.status_code == 422
        assert client.get("/api/settings/push").json()["version"] == 0


def test_concurrent_settings_edits_do_not_silently_overwrite(tmp_path):
    with TestClient(create_app(Settings(database=tmp_path / "ops.sqlite3"))) as client:
        with ThreadPoolExecutor(max_workers=2) as executor:
            responses = list(executor.map(lambda group: client.put("/api/settings/push", json={
                "group_id": group, "expected_version": 0}), ("100000000000000011", "100000000000000012")))
        assert sorted(response.status_code for response in responses) == [200, 409]
        winner = next(response.json() for response in responses if response.status_code == 200)
        loser = next(response.json() for response in responses if response.status_code == 409)
        assert loser["error"]["code"] == "STALE_SETTINGS"
        assert client.get("/api/settings/push").json() == winner


def test_paired_notice_uses_the_original_image_target_even_after_default_changes(tmp_path):
    settings = Settings(database=tmp_path / "ops.sqlite3", environment="test", robot_group_id="100000000000000011")
    with TestClient(create_app(settings)) as client:
        record = start(client, client.post("/api/handovers/current").json())
        action(client, record, "/deliveries/brief", {"image": PNG, "failure_mode": "brief-failed"}, status=502)
        failed = get(client, record)
        assert failed["deliveries"]["brief"]["group_id"] == "100000000000000011"
        save_group(client, "100000000000000012")
        record = action(client, failed, "/deliveries/brief")
        brief = record["deliveries"]["brief"]
        assert brief["group_id"] == brief["receipt"]["group_id"] == "100000000000000011"
        record = action(client, record, "/deliveries/notice")
        notice = record["deliveries"]["notice"]
        assert notice["group_id"] == notice["receipt"]["group_id"] == "100000000000000011"
        save_group(client, "100000000000000013", version=1)
        record = action(client, record, "/deliveries/brief")
        assert record["deliveries"]["brief"] == brief
        assert record["deliveries"]["notice"] == notice
        activity = client.get(f"/api/handovers/{record['id']}/activity").json()
        assert [item["group_id"] for item in activity["delivery_history"]] == ["100000000000000011", "100000000000000011"]


def test_setting_change_during_send_cannot_retarget_in_flight_task(tmp_path):
    started, release = Event(), Event()

    class SlowMessenger(SimulatedMessenger):
        def send_image(self, png, **kwargs):
            started.set()
            assert release.wait(5)
            return super().send_image(png, **kwargs)

    settings = Settings(database=tmp_path / "ops.sqlite3", robot_group_id="100000000000000011")
    with TestClient(create_app(settings, messenger=SlowMessenger())) as client:
        record = start(client, client.post("/api/handovers/current").json())
        with ThreadPoolExecutor(max_workers=1) as executor:
            future = executor.submit(lambda: action(client, record, "/deliveries/brief", {"image": PNG}))
            try:
                assert started.wait(5)
                save_group(client, "100000000000000012")
            finally:
                release.set()
            sent = future.result()
        assert sent["deliveries"]["brief"]["group_id"] == "100000000000000011"
        assert sent["deliveries"]["brief"]["receipt"]["group_id"] == "100000000000000011"
        assert client.get("/api/settings/push").json()["group_id"] == "100000000000000012"


def test_legacy_delivery_migration_keeps_unknown_target_and_blocks_retry(tmp_path):
    database = tmp_path / "ops.sqlite3"
    settings = Settings(database=database, environment="test")
    with TestClient(create_app(settings)) as client:
        record = start(client, client.post("/api/handovers/current").json())
        action(client, record, "/deliveries/brief", {"image": PNG, "failure_mode": "brief-failed"}, status=502)
        failed = get(client, record)
    # Reproduce a version-2 database, where the delivery row has no target column.
    with sqlite3.connect(database) as connection:
        remove_target_column_for_legacy_fixture(connection)
        connection.execute("DROP TABLE push_settings")
        connection.execute("PRAGMA user_version=2")
    with TestClient(create_app(Settings(database=database, environment="test", robot_group_id="100000000000000014"))) as client:
        saved = get(client, failed)
        assert saved["deliveries"]["brief"]["group_id"] is None
        save_group(client, "100000000000000015")
        error = action(client, saved, "/deliveries/brief", status=409)
        assert error["error"]["code"] == "DELIVERY_TARGET_UNKNOWN"
        assert get(client, saved)["deliveries"]["brief"] == saved["deliveries"]["brief"]
    with sqlite3.connect(database) as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 6


def test_gateway_uses_explicit_task_target_without_mutating_default():
    session = Session()
    sender = WeComMessenger(Settings(robot_url="https://gateway.invalid/send", robot_group_id="100000000000000002"),
                            session=session, verify_response=lambda response: "sent")
    image = sender.send_image(b"image", task_id="image-task", group_id="100000000000000016")
    text = sender.send_text("正文", task_id="text-task", group_id="100000000000000017")
    assert [call[1]["json"]["groupId"] for call in session.calls] == ["100000000000000016", "100000000000000017"]
    assert sender.group_id == "100000000000000002"
    assert image["group_id"] == "100000000000000016" and text["group_id"] == "100000000000000017"


def test_missing_group_creates_no_task_and_can_send_after_group_is_saved(tmp_path):
    settings = Settings(database=tmp_path / "ops.sqlite3", runtime_mode="production", robot_url="https://gateway.invalid/send")
    session = Session()
    sender = WeComMessenger(settings, session=session, verify_response=lambda response: "sent")
    with TestClient(production_app(settings, messenger=sender)) as client:
        record = start(client, client.post("/api/handovers/current").json())
        error = action(client, record, "/deliveries/brief", {"image": PNG}, status=422)
        assert error["error"]["code"] == "PUSH_GROUP_REQUIRED"
        unchanged = get(client, record)
        assert unchanged["version"] == record["version"]
        assert unchanged["delivery_history"] == []
        assert session.calls == []
        save_group(client, "100000000000000018")
        sent = action(client, record, "/deliveries/brief", {"image": PNG})
        assert sent["deliveries"]["brief"]["status"] == "success"
        assert sent["deliveries"]["brief"]["group_id"] == "100000000000000018"
        assert sent["deliveries"]["brief"]["attempts"] == 1
        assert session.calls[0][1]["json"]["groupId"] == "100000000000000018"


@pytest.mark.parametrize("legacy_target", ["ops-handover-demo", "00099999999999999999999999"])
def test_legacy_success_uses_receipt_target_without_rewriting_history(tmp_path, legacy_target):
    database = tmp_path / "ops.sqlite3"
    with TestClient(create_app(Settings(database=database, robot_group_id="100000000000000021"))) as client:
        record = start(client, client.post("/api/handovers/current").json())
        sent = action(client, record, "/deliveries/brief", {"image": PNG})
        original = sent["deliveries"]["brief"]
    with sqlite3.connect(database) as connection:
        original["group_id"] = legacy_target
        original["receipt"]["group_id"] = legacy_target
        connection.execute("UPDATE deliveries SET receipt=?", (json.dumps(original["receipt"]),))
        original_receipt = connection.execute("SELECT receipt FROM deliveries").fetchone()[0]
        remove_target_column_for_legacy_fixture(connection)
        connection.execute("PRAGMA user_version=2")
    with TestClient(create_app(Settings(database=database, robot_group_id="100000000000000022"))) as client:
        saved = get(client, sent)
        assert saved["deliveries"]["brief"] == original
        summary = client.get(f"/api/handovers/{sent['id']}/summary").json()
        assert summary["deliveries"]["brief"]["group_id"] == legacy_target
        activity = client.get(f"/api/handovers/{sent['id']}/activity").json()
        assert activity["delivery_history"][0]["group_id"] == legacy_target
        duplicate = action(client, saved, "/deliveries/brief")
        assert duplicate["deliveries"]["brief"] == original
    with sqlite3.connect(database) as connection:
        assert connection.execute("SELECT group_id,receipt FROM deliveries").fetchone() == (None, original_receipt)


@pytest.mark.parametrize("group", ["00000123", "900719925474099312345678901234567890", "0" * 200])
def test_digit_string_is_preserved_in_settings_database_and_gateway_payload(tmp_path, group):
    settings = Settings(database=tmp_path / "ops.sqlite3", runtime_mode="production", robot_url="https://gateway.invalid/send")
    session = Session()
    sender = WeComMessenger(settings, session=session, verify_response=lambda response: "sent")
    with TestClient(production_app(settings, messenger=sender)) as client:
        saved = save_group(client, "  " + group + "  ")
        assert saved["group_id"] == group and isinstance(saved["group_id"], str)
        record = start(client, client.post("/api/handovers/current").json())
        sent = action(client, record, "/deliveries/brief", {"image": PNG})
        assert sent["deliveries"]["brief"]["group_id"] == group
        assert sent["deliveries"]["brief"]["receipt"]["group_id"] == group
        assert session.calls[0][1]["json"]["groupId"] == group
    with TestClient(create_app(settings)) as client:
        assert client.get("/api/settings/push").json()["group_id"] == group
    with sqlite3.connect(settings.database) as connection:
        assert connection.execute("SELECT group_id,typeof(group_id) FROM push_settings").fetchone() == (group, "text")


@pytest.mark.parametrize("configured", ["legacy-demo-group", "１２３", "123 456", "+123", "1" * 201, " 123 "])
def test_invalid_environment_group_is_not_converted_or_saved_as_delivery(tmp_path, configured):
    settings = Settings(database=tmp_path / "ops.sqlite3", runtime_mode="production", robot_url="https://gateway.invalid/send",
                        robot_group_id=configured)
    session = Session()
    sender = WeComMessenger(settings, session=session, verify_response=lambda response: "sent")
    with TestClient(production_app(settings, messenger=sender)) as client:
        configuration = client.get("/api/settings/push").json()
        assert configuration["group_id"] == configured
        assert configuration["source"] == "environment"
        record = start(client, client.post("/api/handovers/current").json())
        error = action(client, record, "/deliveries/brief", {"image": PNG}, status=422)
        assert error["error"]["code"] == "INVALID_PUSH_GROUP"
        assert get(client, record)["delivery_history"] == []
        assert get(client, record)["version"] == record["version"]
        assert session.calls == []


def test_existing_failed_task_keeps_legacy_target_instead_of_using_new_default(tmp_path):
    settings = Settings(database=tmp_path / "ops.sqlite3", environment="test")
    with TestClient(create_app(settings)) as client:
        record = start(client, client.post("/api/handovers/current").json())
        action(client, record, "/deliveries/brief", {"image": PNG, "failure_mode": "brief-failed"}, status=502)
        failed = get(client, record)
        with sqlite3.connect(settings.database) as connection:
            connection.execute("UPDATE deliveries SET group_id='ops-handover-demo'")
        save_group(client, "0001234567890123456789")
        sent = action(client, failed, "/deliveries/brief")
        assert sent["deliveries"]["brief"]["group_id"] == "ops-handover-demo"
        assert sent["deliveries"]["brief"]["receipt"]["group_id"] == "ops-handover-demo"
