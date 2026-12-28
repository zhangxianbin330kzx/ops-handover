"""撤回说明复核后，保留原交接流程与已经写入的历史数据。"""
import json

import pytest

from backend.app.main import create_app
from backend.tests.client import TestClient
from backend.tests.test_exception_handover import anomalies
from backend.tests.test_handover_api import PNG, action, check_remaining, client, create, get, settings, submit
from backend.tests.test_history_management import manage, trash


def saved_tables(store, names):
    with store.connection() as connection:
        return {name: [tuple(row) for row in connection.execute("SELECT * FROM " + name + " ORDER BY rowid")]
                for name in names}


@pytest.fixture
def legacy_review_database(client, anomalies):
    pending = submit(client, create(client, scenario="sample"))
    store = client.app.extensions["handover_service"].store
    # 使用已撤回版本的真实列结构构造旧库；运行代码不再创建或读取这些表。
    with store.connection(write=True) as connection:
        connection.execute("CREATE TABLE reason_reviews ("
                           "id TEXT PRIMARY KEY,version INTEGER NOT NULL,handover_id TEXT NOT NULL REFERENCES handovers(id),"
                           "handover_date TEXT NOT NULL,handover TEXT NOT NULL,revision INTEGER NOT NULL,item_id TEXT NOT NULL,"
                           "item_group TEXT NOT NULL,title TEXT NOT NULL,original_reason TEXT NOT NULL,"
                           "status TEXT NOT NULL CHECK(status IN ('pending','review','resolved')),message TEXT NOT NULL,"
                           "due_at TEXT,requested_due_at TEXT,created_at TEXT NOT NULL,updated_at TEXT NOT NULL,"
                           "people TEXT NOT NULL,runtime_mode TEXT NOT NULL,UNIQUE(handover_id,revision,item_id))")
        connection.execute("CREATE TABLE reason_review_events ("
                           "id INTEGER PRIMARY KEY AUTOINCREMENT,review_id TEXT NOT NULL REFERENCES reason_reviews(id),"
                           "action TEXT NOT NULL,content TEXT NOT NULL,at TEXT NOT NULL)")
        for item, status in zip(pending["exception_items"], ("pending", "review", "resolved")):
            review_id = "legacy-" + item["id"]
            stamp = pending["created_at"]
            people = {role: pending["people"][role]["name"] for role in ("outgoing", "incoming")}
            connection.execute("INSERT INTO reason_reviews VALUES(?,1,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                               (review_id, pending["id"], pending["handover_date"], pending["handover"], pending["revision"],
                                item["id"], item["group"], item["title"], item["reason"], status, "历史补充要求，原样保留",
                                "2026-11-01T12:00:00+08:00", "2026-11-01T12:00:00+08:00", stamp, stamp,
                                json.dumps(people), "demo"))
            connection.execute("INSERT INTO reason_review_events(review_id,action,content,at) VALUES(?,?,?,?)",
                               (review_id, "request", "历史说明复核记录", stamp))
        connection.execute("PRAGMA user_version=6")
    return pending, store


def test_reason_capture_keeps_plain_text_without_retired_quality_workflow(client, anomalies):
    record = create(client, scenario="sample")
    assert action(client, record, "/submit", status=422)["error"]["code"] == "EXCEPTION_REASONS_REQUIRED"
    reasons = {item["id"]: reason for item, reason in zip(record["exception_items"],
               ("上游连接中断", "磁满", "已处理2台，另1台待修", "根因待查，已交网络组排查", "任务重试失败"))}
    saved = action(client, record, "", {"exception_reasons": reasons}, method="PATCH")
    assert saved["exception_reasons"] == reasons
    ready = action(client, saved, "/submit")
    image = action(client, ready, "/deliveries/brief", {"image": PNG})
    pending = action(client, image, "/deliveries/notice")
    assert pending["phase"] == "PENDING_CONFIRM"
    confirmed = action(client, check_remaining(client, pending), "/confirm")
    assert confirmed["phase"] == "CONFIRMED"
    assert confirmed["exception_reasons"] == reasons
    with client.app.extensions["handover_service"].store.connection() as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 6
        assert connection.execute("SELECT name FROM sqlite_master WHERE name IN ('reason_reviews','reason_review_events')").fetchall() == []


def test_legacy_review_database_stays_readable_without_blocking_confirmation_or_trash(legacy_review_database, settings):
    pending, store = legacy_review_database
    tables = ("handovers", "snapshots", "round_history", "deliveries", "events", "reason_reviews", "reason_review_events")
    before = saved_tables(store, tables)
    with TestClient(create_app(settings)) as restarted:
        assert saved_tables(store, tables) == before
        restored = get(restarted, pending)
        assert restored["version"] == pending["version"]
        assert restored["exception_reasons"] == pending["exception_reasons"]
        assert restored["delivery_history"] == pending["delivery_history"]
        assert restarted.get("/api/handovers").json()[0]["can_delete"] is True
        confirmed = action(restarted, check_remaining(restarted, restored), "/confirm")
        assert confirmed["phase"] == "CONFIRMED"
        manage(restarted, [confirmed])
        manage(restarted, trash(restarted), "restore")
        assert get(restarted, pending)["phase"] == "CONFIRMED"
    store.initialize()
    with store.connection() as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 6
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
    preserved = ("snapshots", "deliveries", "reason_reviews", "reason_review_events")
    assert saved_tables(store, preserved) == {name: before[name] for name in preserved}


def test_retired_review_routes_cannot_read_or_mutate_preserved_records(legacy_review_database, settings):
    pending, store = legacy_review_database
    scoped = "/api/handovers/{}/reason-reviews".format(pending["id"])
    review_id = "legacy-" + pending["exception_items"][0]["id"]
    case = "/api/reason-reviews/" + review_id
    tables = ("handovers", "snapshots", "deliveries", "events", "reason_reviews", "reason_review_events")
    before = saved_tables(store, tables)
    with TestClient(create_app(settings)) as restarted:
        for path in ("/api/reason-reviews", case, scoped + "?revision=" + str(pending["revision"])):
            assert restarted.get(path).status_code == 404
        requests = ((scoped, {"revision": pending["revision"], "item_id": pending["exception_items"][0]["id"], "message": "继续要求补充"}),
                    (case + "/actions", {"expected_version": 1, "action": "resolve", "content": "尝试修改旧复核记录"}))
        for path, body in requests:
            # 有静态文件 GET 通配路由时 Flask 返回 405，否则返回 404；均没有监管处理器。
            assert restarted.post(path, json=body).status_code in (404, 405)
    assert saved_tables(store, tables) == before


def test_startup_recovers_only_manual_image_and_notice_deliveries(client):
    pending = submit(client, create(client))
    store = client.app.extensions["handover_service"].store
    with store.connection(write=True) as connection:
        connection.execute("UPDATE deliveries SET status='sending',receipt=NULL WHERE handover_id=?", (pending["id"],))
        connection.execute("INSERT INTO deliveries(task_id,handover_id,revision,stage,kind,status,content,content_hash,attempts,receipt,error,group_id,created_at,updated_at) "
                           "SELECT task_id||':reminder',handover_id,revision,stage,'reminder','sending',content,content_hash,attempts,receipt,error,group_id,created_at,updated_at "
                           "FROM deliveries WHERE handover_id=? AND kind='notice'", (pending["id"],))
        reminder = tuple(connection.execute("SELECT * FROM deliveries WHERE kind='reminder'").fetchone())
    store.initialize()
    with store.connection() as connection:
        assert {row["kind"]: row["status"] for row in connection.execute("SELECT kind,status FROM deliveries")} == {
            "brief": "unknown", "notice": "unknown", "reminder": "sending"}
        assert tuple(connection.execute("SELECT * FROM deliveries WHERE kind='reminder'").fetchone()) == reminder
