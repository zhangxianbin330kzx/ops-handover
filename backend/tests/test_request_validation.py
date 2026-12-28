from uuid import UUID, uuid4

import pytest

from backend.app.config import Settings
from backend.app.main import create_app
from backend.tests.client import TestClient
from backend.tests.test_handover_api import action, create, get, manual, submit


@pytest.fixture
def client(tmp_path):
    with TestClient(create_app(Settings(database=tmp_path / "validation.sqlite3", environment="test"))) as client:
        yield client


@pytest.mark.parametrize("fields", [
    {"unexpected": "not allowed"}, {"request_id": "not-a-uuid"}, {"request_id": 17},
    {"request_id": None}, {"handover": "MORNING"}, {"handover": []},
    {"scenario": "unknown"}, {"handover_date": "2026-02-30"},
    {"handover_date": "2026/10/29"}, {"handover_date": {}},
    {"handover_date": "0001-01-01"},
])
def test_invalid_create_fields_never_create_a_record(client, fields):
    payload = {"request_id": str(uuid4()), "handover": "morning", "handover_date": "2026-10-29"}
    payload.update(fields)
    response = client.post("/api/handovers", json=payload)
    assert response.status_code == 422, response.text
    assert client.get("/api/handovers").json() == []


def test_valid_uuid_and_leap_day_are_preserved(client):
    request_id = str(uuid4())
    record = create(client, day="2028-02-29", request_id=request_id)
    assert UUID(record["id"])
    assert record["handover_date"] == "2028-02-29"
    assert create(client, day="2028-02-29", request_id=request_id)["id"] == record["id"]


@pytest.mark.parametrize("payload", [None, [], "body", 12, True])
def test_required_request_body_must_be_a_json_object(client, payload):
    response = client.post("/api/handovers", json=payload)
    assert response.status_code == 422, response.text
    assert client.get("/api/handovers").json() == []


@pytest.mark.parametrize("content", [b'{"handover":', b'{"handover":"morning",}', b'\xff'])
def test_malformed_json_is_reported_without_creating_a_record(client, content):
    response = client.post("/api/handovers/current", content=content,
                           headers={"Content-Type": "application/json"})
    assert response.status_code == 422, response.text
    assert response.headers["content-type"].startswith("application/json")
    assert client.get("/api/handovers").json() == []


def test_escaped_surrogate_date_is_rejected_without_entering_the_date_parser(client):
    content = (b'{"request_id":"' + str(uuid4()).encode("ascii") +
               br'","handover":"morning","handover_date":"\ud800"}')
    response = client.post("/api/handovers", content=content,
                           headers={"Content-Type": "application/json"})
    assert response.status_code == 422, response.text
    assert client.get("/api/handovers").json() == []


@pytest.mark.parametrize("field", ["manual_title", "notice_content"])
def test_escaped_surrogate_text_is_rejected_without_saving(client, field):
    record = create(client)
    content = b'{"expected_version":' + str(record["version"]).encode("ascii")
    if field == "manual_title":
        content += br',"manuals":[{"title":"\ud800","owner":"test"}]}'
        method, suffix = "PATCH", ""
    else:
        content += b',"context":"' + record["notice_context"].encode("ascii") + br'","content":"\ud800"}'
        method, suffix = "PUT", "/notice"
    response = client.request(method, "/api/handovers/" + record["id"] + suffix, content=content,
                              headers={"Content-Type": "application/json"})
    assert response.status_code == 422, response.text
    saved = get(client, record)
    assert saved["version"] == record["version"]
    assert saved["revision"] == record["revision"]
    assert saved["manuals"] == record["manuals"]
    assert saved["notice"] == record["notice"] and saved["notice_customized"] is False


@pytest.mark.parametrize("path", ["versions", "rounds"])
def test_sqlite_integer_overflow_in_history_path_is_rejected(client, path):
    record = create(client)
    response = client.get("/api/handovers/" + record["id"] + "/" + path + "/9223372036854775808")
    assert response.status_code == 422, response.text
    assert get(client, record)["version"] == record["version"]


@pytest.mark.parametrize("fields", [
    {"expected_version": {}}, {"expected_version": 1.5}, {"expected_version": None},
    {"manuals": None}, {"manuals": {}}, {"manuals": ["not an object"]},
    {"manuals": [dict(manual(), unexpected="not allowed")]},
    {"manuals": [dict(manual(), id="not-a-uuid")]},
    {"manuals": [dict(manual(), title=123)]},
    {"manuals": [dict(manual(), source="unknown")]},
    {"picks": {"other_role": "person"}}, {"picks": []},
    {"advice_state": "unknown"}, {"brief_item_ids": [123]},
])
def test_invalid_draft_fields_never_change_the_saved_record(client, fields):
    record = create(client)
    response = client.patch("/api/handovers/" + record["id"],
                            json=dict({"expected_version": record["version"]}, **fields))
    assert response.status_code == 422, response.text
    saved = get(client, record)
    assert saved["version"] == record["version"]
    assert saved["revision"] == record["revision"]
    assert saved["manuals"] == []


def test_manual_limit_accepts_two_hundred_and_rejects_two_hundred_one(client):
    record = create(client)
    entries = [manual("补充事项 %d" % index) for index in range(201)]
    action(client, record, "", {"manuals": entries}, method="PATCH", status=422)
    assert get(client, record)["version"] == record["version"]
    saved = action(client, record, "", {"manuals": entries[:200]}, method="PATCH")
    assert len(saved["manuals"]) == 200
    assert len({item["id"] for item in saved["manuals"]}) == 200


def test_brief_selection_limit_is_validated_before_saving(client):
    record = action(client, create(client), "", {"manuals": [manual(str(index)) for index in range(6)]}, method="PATCH")
    ids = [item["id"] for item in record["items"] if item["key"] == "todos"]
    assert len(ids) == 6
    action(client, record, "", {"manuals": record["manuals"], "brief_item_ids": ids}, method="PATCH", status=422)
    assert get(client, record)["version"] == record["version"]
    saved = action(client, record, "", {"manuals": record["manuals"], "brief_item_ids": ids[:5]}, method="PATCH")
    assert saved["brief_item_ids"] == ids[:5]


def test_selected_bulk_limit_accepts_one_hundred_and_rejects_one_hundred_one(client):
    record = action(client, create(client), "", {"manuals": [manual(str(index)) for index in range(101)]}, method="PATCH")
    record = submit(client, record)
    ids = [item["id"] for item in record["items"] if item["key"] == "todos"]
    assert len(ids) == 101
    action(client, record, "/checks/bulk", {"group": "todos", "checked": True, "item_ids": ids}, status=422)
    assert get(client, record)["version"] == record["version"]
    saved = action(client, record, "/checks/bulk", {"group": "todos", "checked": True, "item_ids": ids[:100]})
    assert all(saved["checks"][item_id] is True for item_id in ids[:100])
    assert not saved["checks"].get(ids[100], False)


def test_nullable_fields_keep_their_documented_meanings(client):
    first = client.post("/api/handovers/current", json=None)
    assert first.status_code == 200, first.text
    again = client.post("/api/handovers/current", json={"handover": None}).json()
    assert again["id"] == first.json()["id"]
    record = action(client, create(client), "", {
        "manuals": [dict(manual(), id=None)], "advice_state": None, "brief_item_ids": None,
    }, method="PATCH")
    assert UUID(record["manuals"][0]["id"])
    assert record["advice_state"] is None and record["brief_item_ids"] == []
    record = action(client, record, "/recollect", {"scenario": None})
    record = submit(client, record)
    item_id = record["items"][0]["id"]
    record = action(client, record, "/checks", {"item_id": item_id, "checked": None, "note": "保留批注"}, method="PATCH")
    assert not record["checks"].get(item_id, False) and record["notes"][item_id] == "保留批注"
    record = action(client, record, "/checks", {"item_id": item_id, "checked": True, "note": None}, method="PATCH")
    assert record["checks"][item_id] is True and record["notes"][item_id] == "保留批注"


@pytest.mark.parametrize("query", [
    {"revision": "not-an-int"}, {"page": "1.5"}, {"page": "-1"}, {"page_size": "30"},
    {"group": "unknown"}, {"check_state": "unknown"}, {"sort": "unknown"}, {"q": "字" * 2001},
])
def test_invalid_list_query_is_rejected_without_mutation(client, query):
    record = create(client)
    params = dict({"revision": record["revision"]}, **query)
    response = client.get("/api/handovers/" + record["id"] + "/items", params=params)
    assert response.status_code == 422, response.text
    assert get(client, record)["version"] == record["version"]
