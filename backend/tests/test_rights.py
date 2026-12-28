from datetime import date

import pytest

from backend import site_adapters
from backend.app.config import Settings
from backend.app.integrations.supplemental import collect_supplemental, effective_supplemental
from backend.tests.test_handover_api import action, create, get, production_app, submit, client, settings
from backend.tests.client import TestClient


@pytest.mark.parametrize("wrapped", [True, False])
def test_site_function_receives_handover_day_and_keeps_independent_counts(monkeypatch, tmp_path, wrapped):
    calls = []
    orders = ["A-20261001", "A-20261001", "B-123"]

    def collect(day, handover):
        calls.append((day, handover))
        data = {"db_rightsApply_orders": orders, "sys_rightApply_orderCount": {"A": 3, "B": 5, "C": 3}}
        return {"code": 0, "data": data} if wrapped else data

    monkeypatch.setattr(site_adapters, "collect_rights", collect)
    day = date(2026, 10, 30)
    with TestClient(production_app(Settings(runtime_mode="production", database=tmp_path/"rights.sqlite3"))) as client:
        evening = create(client, handover="evening", scenario="sample", day=day.isoformat())
        data = evening["snapshot"]["supplemental"]["rights"]["data"]
        assert [row["number"] for row in data["orders"]] == orders
        assert len({row["id"] for row in data["orders"]}) == 3
        assert "【高权工单】\n高权工单 3 个" in evening["notice"]
        assert "权限申请涉及 3 个系统\nAx3、Bx5、Cx3" in evening["notice"]
        ids = [i["id"] for i in evening["items"] if i["key"] == "rights"]
        assert ids == [row["id"] for row in data["orders"]]
        morning = create(client, handover="morning", scenario="sample", day=day.isoformat())
        assert "rights" not in morning["snapshot"]["supplemental"] and "高权工单" not in morning["notice"]
        assert calls == [(day, "evening")]


def test_selected_orders_can_be_checked_in_bulk_and_other_pages_remain_required(client):
    pending = submit(client, create(client, handover="evening"))
    rights = [i for i in pending["items"] if i["key"] == "rights"]
    others = [i["id"] for i in pending["items"] if i["key"] != "rights"]
    for group in ("all", "rights"):
        action(client, pending, "/checks/bulk", {"group": group, "checked": True}, status=422)
        assert get(client, pending)["checks"] == pending["checks"]
    pending = action(client, pending, "/checks/bulk", {"group":"all", "item_ids":others, "checked":True})
    selection = [i["id"] for i in rights[:3]]
    pending = action(client, pending, "/checks/bulk", {"group":"rights", "item_ids":selection, "checked":True})
    assert all(pending["checks"].get(i["id"], False) == (i["id"] in selection) for i in rights)
    pending = action(client, pending, "/checks/bulk", {"group":"rights", "item_ids":selection[1:], "checked":False})
    for item in rights[1:]:
        assert action(client, pending, "/confirm", status=422)["error"]["code"] == "INCOMPLETE_CHECKS"
        pending = action(client, pending, "/checks", {"item_id": item["id"], "checked": True}, method="PATCH")
    done = action(client, pending, "/confirm")
    assert all(done["round_history"][0]["checks"][i["id"]] for i in rights)


@pytest.mark.parametrize("response,status", [
    ({"code":9, "data":{}}, "error"),
    ({"code":False, "data":{}}, "error"),
    ({"code":0, "data":None}, "no_data"),
    ({"code":0, "data":{"db_rightsApply_orders":[]}}, "error"),
    ({"code":0, "data":{"db_rightsApply_orders":[], "sys_rightApply_orderCount":{"A":-1}}}, "error"),
    ({"code":0, "data":{"db_rightsApply_orders":[], "sys_rightApply_orderCount":{"A":2}}}, "ok"),
])
def test_empty_and_invalid_data(monkeypatch, response, status):
    from backend.app.integrations.rights import review_items, rights_notice_lines
    monkeypatch.setattr(site_adapters, "collect_rights", lambda day, handover: response)
    module = collect_supplemental("production", date(2026,10,30), "evening")["rights"]
    assert module["status"] == status
    assert [i["id"] for i in review_items(module)] == ["rights-review"]
    lines = " ".join(rights_notice_lines(module))
    if status == "ok":
        assert "本次无高权工单" in lines and "Ax2" in lines
    else:
        assert "待核实" in lines and "本次无高权工单" not in lines


def test_legacy_evening_without_rights_keeps_original_scope():
    assert "rights" not in effective_supplemental({"supplemental":{}}, "evening")
