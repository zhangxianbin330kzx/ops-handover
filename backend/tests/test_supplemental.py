from datetime import date

import pytest

from backend import site_adapters
from backend.app.integrations.supplemental import collect_supplemental, effective_supplemental, notice_lines, validate_online
from backend.app.errors import IntegrationNoData, IntegrationNotConfigured
from backend.tests.test_handover_api import client, create, settings


DAY = date(2026, 10, 29)


def test_demo_does_not_call_external_optional_adapters(monkeypatch):
    def forbidden(*args):
        raise AssertionError("external adapter called in demo")
    monkeypatch.setattr(site_adapters, "collect_online", forbidden)
    monkeypatch.setattr(site_adapters, "collect_batch", forbidden)
    values = collect_supplemental("demo", DAY, "evening")
    assert values["online"]["source"] == "sample"
    assert values["online"]["data"][0]["east"] == 60.0
    assert len(values["online"]["data"]) == 9
    added = values["online"]["data"][4:]
    assert [row["code"] for row in added] == ["DEMO05", "DEMO06", "DEMO07", "DEMO08", "DEMO09"]
    assert all("演示" in row["name"] for row in added)
    assert values["batch"]["source"] == "sample"
    assert len(values["batch"]["data"]) == 5
    assert sum(row["job_remains"] for row in values["batch"]["data"]) == 635


@pytest.mark.parametrize("exception,status", [(IntegrationNotConfigured, "unconfigured"),
                                             (IntegrationNoData, "no_data"), (RuntimeError, "error")])
def test_production_missing_sources_remain_distinct_and_safe(monkeypatch, exception, status):
    monkeypatch.setattr("backend.app.integrations.supplemental.demo_supplemental",
                        lambda *args, **kwargs: pytest.fail("production cannot use demo supplemental values"))
    def missing(*args):
        raise exception("secret-cookie-must-not-leak")
    monkeypatch.setattr(site_adapters, "collect_online", missing)
    monkeypatch.setattr(site_adapters, "collect_batch", missing)
    monkeypatch.setattr(site_adapters, "collect_maintenance", missing)
    monkeypatch.setattr(site_adapters, "collect_alert_events", missing)
    monkeypatch.setattr(site_adapters, "collect_rights", missing)
    values = collect_supplemental("production", DAY, "evening")
    assert all(item["status"] == status and item["data"] is None for item in values.values())
    assert "secret-cookie" not in str(values)
    batch, lines = notice_lines({"runtime_mode": "production", "supplemental": values}, "evening")
    text = batch + "\n" + "\n".join(lines)
    assert "60% / 40%" not in text and "EXAMPLE-BATCH-001" not in text and "失败批次 0" not in text
    assert "待核实" in text


def test_production_optional_values_preserve_unknowns_and_real_zero(monkeypatch):
    monkeypatch.setattr("backend.app.integrations.supplemental.demo_supplemental",
                        lambda *args, **kwargs: pytest.fail("production cannot use demo supplemental values"))
    monkeypatch.setattr(site_adapters, "collect_online", lambda *args: [
        {"code": "REAL", "name": "实际系统", "east": 0, "west": 100, "autoSwitch": False},
        {"code": "UNKNOWN", "name": "待发布系统", "east": None, "west": None, "autoSwitch": None},
    ])
    monkeypatch.setattr(site_adapters, "collect_batch", lambda *args: {"summary": "查询窗口内仍有一个批次运行", "details": ["来自现场查询"]})
    values = collect_supplemental("production", DAY, "evening")
    assert values["online"]["data"][1]["east"] is None
    batch, lines = notice_lines({"runtime_mode": "production", "supplemental": values}, "evening")
    assert "演示" not in batch + str(lines)
    assert lines[1:] == ["REAL：机房A 0% / 机房B 100%", "UNKNOWN：机房A 未提供 / 机房B 未提供",
                         "自动切换：已关闭 REAL；待核实 UNKNOWN"]
    assert "仍有一个批次运行" in batch


@pytest.mark.parametrize("value", [None, [], {}])
def test_no_online_rows_do_not_manufacture_sample_systems(monkeypatch, value):
    monkeypatch.setattr(site_adapters, "collect_online", lambda *args: value)
    result = collect_supplemental("production", DAY, "morning")["online"]
    assert result["status"] == "no_data" and result["data"] is None


@pytest.mark.parametrize("fields", [{"east": "80"}, {"east": True}, {"east": -1}, {"east": float("nan")},
                                    {"west": 101}, {"autoSwitch": "false"}])
def test_invalid_online_fields_do_not_become_percentages_or_boolean(monkeypatch, fields):
    monkeypatch.setattr(site_adapters, "collect_online", lambda *args: [{"code": "X", "name": "实际系统", **fields}])
    result = collect_supplemental("production", DAY, "morning")["online"]
    assert result["status"] == "error" and result["data"] is None


def test_legacy_or_missing_snapshot_only_uses_demo_when_identity_is_explicit():
    for snapshot in ({}, {"source": "upstream"}, {"source": "sample", "runtime_mode": "production"}):
        values = effective_supplemental(snapshot, "evening")
        assert all(item["data"] is None for item in values.values())
    legacy = effective_supplemental({"source": "sample"}, "evening")["online"]["data"]
    assert len(legacy) == 4 and all(not row["code"].startswith("DEMO") for row in legacy)


def test_keyed_online_adapter_keeps_system_order_room_names_and_switch_only_system(monkeypatch):
    payload = {
        "ACCT": {"system_name": "S账户处理", "autoSwitch": True, "ROOM-1": "89.0", "ROOM-2": "11.0"},
        "AUTHZ": {"system_name": "授权示例", "autoSwitch": False, "ROOM-1": 90.5, "ROOM-2": "9.5"},
        "DATA": {"system_name": "数据服务示例", "autoSwitch": True, "ROOM-1": "51", "ROOM-2": 49},
        "PAYMENT": {"system_name": "S支付示例", "autoSwitch": True},
    }
    monkeypatch.setattr(site_adapters, "collect_online", lambda *args: payload)
    monkeypatch.setattr(site_adapters, "collect_batch", lambda *args: [])
    values = collect_supplemental("production", DAY, "evening")
    online = values["online"]
    assert online["status"] == "ok" and online["source"] == "upstream"
    rows = online["data"]
    assert [row["code"] for row in rows] == list(payload)
    assert [row["flows"] for row in rows] == [
        [{"room": "ROOM-1", "percent": east}, {"room": "ROOM-2", "percent": west}]
        for east, west in [(89, 11), (90.5, 9.5), (51, 49)]
    ] + [[]]
    assert rows[-1] == {"code": "PAYMENT", "name": "S支付示例", "autoSwitch": True, "flows": []}
    assert all("east" not in row and "west" not in row for row in rows)
    assert validate_online(rows) == rows
    snapshot = {"runtime_mode": "production", "supplemental": values}
    assert effective_supplemental(snapshot, "evening")["online"]["data"] == rows
    _, lines = notice_lines(snapshot, "evening")
    assert "ACCT：ROOM-1 89% / ROOM-2 11%" in lines
    assert "AUTHZ：ROOM-1 90.5% / ROOM-2 9.5%" in lines
    assert "PAYMENT：流量占比未提供" in lines
    assert lines[-1] == "自动切换：已关闭 AUTHZ"


def test_actual_room_names_single_room_unknown_and_zero_are_kept_in_notice():
    rows = validate_online({
        "ONE": {"system_name": "单房", "机房丙": "12.75"},
        "MANY": {"system_name": "多房", "autoSwitch": None, "机房丁": "0", "room-z": None, "name": 37.25},
    })
    assert rows[0]["flows"] == [{"room": "机房丙", "percent": 12.75}]
    assert rows[1]["flows"] == [
        {"room": "机房丁", "percent": 0}, {"room": "room-z", "percent": None}, {"room": "name", "percent": 37.25}]
    online = {"source": "upstream", "status": "ok", "data": rows}
    _, lines = notice_lines({"supplemental": {"online": online}}, "morning")
    assert lines[1] == "ONE：机房丙 12.75%"
    assert lines[2] == "MANY：机房丁 0% / room-z 未提供 / name 37.25%"
    assert lines[-1] == "自动切换：待核实 ONE、MANY"


@pytest.mark.parametrize("fields", [
    {"room": True}, {"room": "NaN"}, {"room": "1e2"}, {"room": ""}, {"room": []},
    {"room": -0.01}, {"room": "100.000000000000000001"}, {"room": "90%"}, {"room": float("inf")},
    {"autoSwitch": "true"}, {" ": "45"}, {"room": 1, " room ": 2},
])
def test_invalid_keyed_online_payloads_are_not_shown_as_zero_or_demo(monkeypatch, fields):
    monkeypatch.setattr(site_adapters, "collect_online", lambda *args: {"SYS": {"system_name": "系统", **fields}})
    monkeypatch.setattr(site_adapters, "collect_batch", lambda *args: [])
    values = collect_supplemental("production", DAY, "morning")
    assert values["online"]["status"] == "error" and values["online"]["data"] is None
    _, lines = notice_lines({"supplemental": values}, "morning")
    assert "数据获取失败" in lines[1] and "%" not in lines[1] and "待核实" in lines[1]


def test_saved_supplemental_survives_later_adapter_changes(monkeypatch):
    values = collect_supplemental("demo", DAY, "morning")
    snapshot = {"runtime_mode": "demo", "supplemental": values}
    returned = effective_supplemental(snapshot, "evening")
    assert returned["batch"]["data"] == values["batch"]["data"]
    returned["batch"]["data"][0]["job_remains"] = 0
    assert values["batch"]["data"][0]["job_remains"] == 398
    returned["online"]["data"][0]["east"] = 1
    assert values["online"]["data"][0]["east"] == 60.0


def test_seven_system_snapshot_keeps_summary_notice_and_image_version_in_sync(client, monkeypatch):
    def seven_systems(mode, day, handover):
        values = collect_supplemental(mode, day, handover)
        values["online"]["data"] = values["online"]["data"][:7]
        return values

    monkeypatch.setattr("backend.app.service.collect_supplemental", seven_systems)
    created = create(client, "evening", "sample", day="2026-11-09")
    # 后续采集恢复九系统样例，已保存的卡片、文字与图片版本仍只读取原七系统快照。
    monkeypatch.setattr("backend.app.service.collect_supplemental", collect_supplemental)
    path = "/api/handovers/" + created["id"]
    responses = [client.get(path), client.get(path + "/summary"), client.get(path + "/versions/1")]
    assert all(response.status_code == 200 for response in responses)
    record, summary, version = [response.json() for response in responses]
    online = record["snapshot"]["supplemental"]["online"]
    assert [row["code"] for row in online["data"]] == ["ORDER", "USER", "INVENTORY", "PAYMENT", "DEMO05", "DEMO06", "DEMO07"]
    assert summary["snapshot"]["supplemental"]["online"] == version["snapshot"]["supplemental"]["online"] == online
    assert summary["notice"] == record["notice"] == created["notice"] == summary["notice_generated"]
    assert not summary["notice_customized"] and record["delivery_history"] == []
    assert "DEMO08" not in summary["notice"] and "DEMO09" not in summary["notice"]
    traffic = summary["notice"].split("【交易流量监控（演示）】\n", 1)[1].split("\n\n", 1)[0]
    assert traffic.splitlines() == [
        "ORDER：机房A 60% / 机房B 40%", "USER：机房A 55% / 机房B 45%",
        "INVENTORY：机房A 50% / 机房B 50%", "PAYMENT：机房A 65% / 机房B 35%",
        "DEMO05：机房A 70% / 机房B 30%", "DEMO06：机房A 50% / 机房B 30% / 机房C 20%",
        "DEMO07：机房A 0% / 机房B 100%", "自动切换：已关闭 USER、DEMO06；待核实 PAYMENT",
    ]


def test_traffic_notice_lists_shares_once_and_summarizes_all_enabled():
    systems = {
        "ACT": {"system_name":"账户处理", "autoSwitch":True, "BJ-DB":"90.5", "BJ-NFX":"9.5"},
        "PAY": {"system_name":"支付平台", "autoSwitch":True, "BJ-MP":"34.57", "BJ-DB":"65.43"},
    }
    online = {"source":"upstream", "status":"ok", "data":validate_online(systems)}
    _, lines = notice_lines({"supplemental":{"online": online}}, "evening")
    assert lines == ["【交易流量监控】", "ACT：BJ-DB 90.5% / BJ-NFX 9.5%",
                     "PAY：BJ-MP 34.57% / BJ-DB 65.43%", "自动切换：全部开启"]
