from copy import deepcopy

import pytest

from backend.app.changes import statistics, automation_label
from backend.app.config import Settings
from backend.app.integrations.collection import GROUPS
from backend.app.main import create_app
from backend.tests.client import TestClient
from backend.tests.test_handover_api import create


@pytest.mark.parametrize("modes,percent,label", [
    ([], None, "—"), (["AUTO", "MANUAL", None], 33.33, "33.33%（1 条类型未提供）"),
    ([None, "OTHER"], 0, "待核实"), (["MANUAL"], 0, "0%"), (["AUTO"], 100, "100%"),
    (["AUTO"] + ["MANUAL"] * 31, 3.12, "3.12%"),
])
def test_automation_counts_unknown_modes_in_denominator(modes, percent, label):
    rows = [{"mode": mode} for mode in modes]
    before = deepcopy(rows)
    stats = statistics(rows)
    assert stats["totalCount"] == len(rows)
    assert stats["autoCount"] + stats["manualCount"] + stats["unknownModeCount"] == len(rows)
    assert stats["autoPercent"] == percent
    assert automation_label(stats) == label
    assert rows == before


class ChangesCollector:
    source = "sample"

    def collect(self, key, day, handover, scenario):
        if key != "changes":
            return []
        groups = {key: [] for key, _ in GROUPS}
        groups["todoCountList"] = [{"orderId": "TEST-{:02d}".format(i), "system": "SYS", "orderStatus": "待实施",
                                    "beater": "甲", "executer": "乙", "mode": "AUTO" if i == 0 else "MANUAL",
                                    "total_cost": 0 if i == 0 else 90} for i in range(32)]
        groups["todoCountList"][-1]["title"] = "夜间维护 Hadoop"
        groups["elseList"] = [{"orderId": "COST-ONLY", "system": "OTHER", "orderStatus": "执行中",
                               "mode": "AUTO", "total_cost": None, "status": "执行中", "basic_info_missing": True}]
        # Deliberately stale upstream totals must not override the actual complete snapshot.
        groups["autoStats"] = {"todoCountList": {"totalCount": 999, "autoPercent": 100}}
        return groups


def test_page_filters_keep_group_statistics_and_preserve_cost_only_orders(tmp_path):
    app = create_app(Settings(database=tmp_path / "changes.sqlite3", environment="test"), collector=ChangesCollector())
    with TestClient(app) as client:
        record = create(client, handover="evening", scenario="sample")
        base = "/api/handovers/" + record["id"]
        expected = record["change_groups"]
        assert expected[1]["totalCount"] == 32 and expected[1]["autoPercent"] == 3.12
        assert "自动化占比：3.12%" in record["notice"]
        assert client.get(base+"/summary").json()["change_groups"] == expected
        assert client.get(base+"/versions/1").json()["change_groups"] == expected
        params = {"revision": 1, "group": "changes", "change_group": "todoCountList"}
        first = client.get(base+"/items", params=params).json()
        second = client.get(base+"/items", params=dict(params, page=2)).json()
        assert len(first["items"]) == 20 and len(second["items"]) == 12
        assert first["total"] == second["total"] == 32
        searched = client.get(base+"/items", params=dict(params, q="维护 hadoop")).json()
        assert searched["total"] == 1 and searched["items"][0]["reference"] == "TEST-31"
        assert searched["group_total"] == first["group_total"] and searched["change_groups"] == expected
        auto = client.get(base+"/items", params=dict(params, execution_mode="AUTO")).json()
        assert auto["total"] == 1 and auto["items"][0]["raw"]["total_cost"] == 0
        none = client.get(base+"/items", params=dict(params, execution_mode="UNKNOWN")).json()
        assert none["total"] == 0
        for result in (first, second, auto, none):
            assert result["change_groups"] == expected
        other = client.get(base+"/items", params=dict(params, change_group="elseList")).json()
        assert other["total"] == 1 and other["items"][0]["raw"]["basic_info_missing"] is True
        assert other["items"][0]["status"] == "执行中"
        assert client.get(base+"/items", params=dict(params, execution_mode="bogus")).status_code == 422
