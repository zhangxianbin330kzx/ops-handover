import pytest

from backend.app.config import Settings
from backend.app.integrations.duty import A_POST, member_key
from backend.app.main import create_app
from backend.tests.client import TestClient
from backend.tests.test_handover_api import PNG, action, check_remaining, create, explain, get, submit


class EmptyCollector:
    source = "sample"

    def collect(self, key, day, handover, scenario):
        return []


class Duty:
    source = "sample"

    def __init__(self, unresolved=(), empty=False):
        self.unresolved, self.empty = unresolved, empty

    def roster(self, day, handover_date, scenario):
        result = {}
        for shift, role in (("night_shift", "outgoing"), ("day_shift", "incoming")):
            people = [{"teamName": A_POST, "userName": role + str(number), "userAccount": role + str(number),
                       "mobilePhone": "1000" + str(number)} for number in (1, 2)]
            result[shift] = ([] if self.empty else people) if role in self.unresolved else people[:1]
        return result


@pytest.mark.parametrize("roles", [("outgoing",), ("incoming",), ("outgoing", "incoming")])
@pytest.mark.parametrize("empty", [False, True])
def test_submission_requires_both_people_and_keeps_unresolved_draft_unchanged(tmp_path, roles, empty):
    app = create_app(Settings(database=tmp_path / "people.sqlite3", environment="test"),
                     collector=EmptyCollector(), duty_provider=Duty(roles, empty))
    with TestClient(app) as client:
        record = explain(client, create(client, scenario="sample"))
        error = action(client, record, "/submit", status=422)
        assert error["error"]["code"] == "HANDOVER_PEOPLE_REQUIRED"
        for role, label in (("outgoing", "交班人"), ("incoming", "接班人")):
            assert (label in error["error"]["message"]) == (role in roles)
        saved = get(client, record)
        assert (saved["phase"], saved["version"], saved["round"]) == ("DRAFT", record["version"], 0)
        assert saved["delivery_history"] == []
        if not empty:
            choices = {role: member_key(saved["snapshot"]["duty"][role]["members"][0]) for role in roles}
            selected = action(client, saved, "", {"picks": choices}, method="PATCH")
            assert submit(client, selected)["phase"] == "PENDING_CONFIRM"


def make_legacy_people_unresolved(service, record):
    with service.store.connection(write=True) as connection:
        saved = service.store.get(connection, record["id"])
        for role in ("outgoing", "incoming"):
            saved["snapshot"]["duty"][role].update(person=None, note="历史排班尚未指定")
        service.store.save(connection, saved)
    return service.get(record["id"])


@pytest.mark.parametrize("image_status", [None, "success", "failed"])
def test_legacy_ready_people_guard_preserves_tasks_and_can_recover_with_new_revision(tmp_path, image_status):
    duty = Duty()
    app = create_app(Settings(database=tmp_path / "ready.sqlite3", environment="test"),
                     collector=EmptyCollector(), duty_provider=duty)
    service = app.extensions["handover_service"]
    with TestClient(app) as client:
        record = action(client, explain(client, create(client, scenario="sample")), "/submit")
        if image_status:
            action(client, record, "/deliveries/brief", {"image": PNG,
                   "failure_mode": "brief-failed" if image_status == "failed" else "success"},
                   status=502 if image_status == "failed" else 200)
            record = get(client, record)
        before = record["deliveries"]["brief"]
        unresolved = make_legacy_people_unresolved(service, record)
        for path in ("/submit", "/deliveries/notice"):
            assert action(client, unresolved, path, status=422)["error"]["code"] == "HANDOVER_PEOPLE_REQUIRED"
        if image_status == "success":
            duplicate = action(client, unresolved, "/deliveries/brief", {"image": PNG})
            assert duplicate["deliveries"]["brief"] == before
        else:
            assert action(client, unresolved, "/deliveries/brief", {"image": PNG}, status=422)["error"]["code"] == "HANDOVER_PEOPLE_REQUIRED"
        assert get(client, unresolved)["deliveries"]["brief"] == before

        duty.unresolved = ("outgoing", "incoming")
        refreshed = action(client, unresolved, "/recollect")
        choices = {role: member_key(refreshed["snapshot"]["duty"][role]["members"][0]) for role in duty.unresolved}
        selected = action(client, refreshed, "", {"picks": choices}, method="PATCH")
        pending = submit(client, selected)
        assert pending["phase"] == "PENDING_CONFIRM" and pending["revision"] > unresolved["revision"]
        if before:
            old_task = next(task for task in pending["delivery_history"] if task["task_id"] == before["task_id"])
            assert old_task == before
            assert pending["deliveries"]["brief"]["task_id"] != before["task_id"]


def test_legacy_pending_confirmation_requires_people_but_remains_readable(tmp_path):
    app = create_app(Settings(database=tmp_path / "confirm.sqlite3", environment="test"),
                     collector=EmptyCollector(), duty_provider=Duty())
    with TestClient(app) as client:
        record = check_remaining(client, submit(client, create(client, scenario="sample")))
        unresolved = make_legacy_people_unresolved(app.extensions["handover_service"], record)
        assert action(client, unresolved, "/confirm", status=422)["error"]["code"] == "HANDOVER_PEOPLE_REQUIRED"
        saved = get(client, unresolved)
        assert (saved["phase"], saved["version"]) == ("PENDING_CONFIRM", unresolved["version"])
        assert client.get("/api/handovers/" + unresolved["id"] + "/summary").status_code == 200
        assert action(client, unresolved, "/recollect")["phase"] == "DRAFT"
