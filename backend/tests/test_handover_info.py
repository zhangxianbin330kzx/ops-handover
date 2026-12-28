from datetime import date

from backend.tests.client import TestClient

from backend import site_adapters
from backend.app import domain
from backend.app.config import Settings
from backend.app.text import plain
from backend.app.integrations.handover_info import event_title, info_notice_lines, overview_preview, validate_info
from backend.app.integrations.supplemental import collect_supplemental, effective_supplemental, demo_supplemental, unavailable
from backend.tests.test_handover_api import check_remaining, action, create, get, production_app, submit, client, settings


def test_source_lists_filter_maintenance_and_keep_event_order_in_saved_display_and_message(monkeypatch, tmp_path):
    day = date(2026, 11, 1)
    monkeypatch.setattr(domain, "now", lambda: "2026-11-01T08:00:00+08:00")
    calls = []
    def maintenance(selected, shift):
        calls.append(("maintenance", selected, shift))
        return [{"informTitle": "当天跨夜维护", "startTime": "2026-11-01 11:00:00", "endTime": "2026-11-02 18:00:00",
                 "informContent": "详细正文", "areaContent": "长连接短暂中断", "informId": 123,
                 "status": "0", "reviewStatus": "1"},
                {"informTitle": "其他日期维护", "startTime": "2026-12-01 11:00:00", "endTime": "2026-12-02 18:00:00"}]
    def events(selected, shift):
        calls.append(("events", selected, shift))
        return [{"eventId": 2222, "eventContent": title, "createTime": "2026-10-21 19:19:29",
                 "eventLevel": "流量切换", "eventRectification": "<p>复核 &amp; 恢复</p><script>SECRET</script>"}
                for title in ["服务切换 >happen_time(切换时间)：内部参数", "INC-2", "第三项", "第四项"]]
    monkeypatch.setattr(site_adapters,"collect_maintenance",maintenance)
    monkeypatch.setattr(site_adapters,"collect_alert_events",events)
    with TestClient(production_app(Settings(runtime_mode="production",database=tmp_path/"info.sqlite3"))) as c:
        record = create(c,handover="morning",scenario="sample",day=day.isoformat())
        assert "【生产事件】" in record["notice"]
        modules = record["snapshot"]["supplemental"]
        assert len(modules["alert_events"]["data"]) == 4
        assert all(row["eventId"] == "2222" for row in modules["alert_events"]["data"])
        assert modules["alert_events"]["data"][0]["eventRectification"] == "复核 & 恢复"
        assert "2026-11-01 11:00 至 2026-11-02 18:00" in record["notice"]
        assert [row["informTitle"] for row in modules["maintenance"]["data"]] == ["当天跨夜维护"]
        assert "其他日期维护" not in record["notice"]
        assert "影响：长连接短暂中断" in record["notice"]
        assert "服务切换…" in record["notice"] and "内部参数" not in record["notice"]
        assert "另有 1 条，见平台。" in record["notice"] and "第四项" not in record["notice"]
        summary = c.get("/api/handovers/"+record["id"]+"/summary").json()
        assert summary["summary"]["groups"]["alert_events"]["record_total"] == 4
        assert summary["summary"]["groups"]["alert_events"]["total"] == 1
        previews = summary["snapshot"]["supplemental"]
        assert previews["alert_events"]["row_count"] == 4 and len(previews["alert_events"]["data"]) == 2
        event_preview = previews["alert_events"]["data"][0]
        assert event_preview["preview_status"] == event_preview["preview_system"] == ""
        assert event_preview["preview_category"] == "流量切换"
        assert event_preview["preview_time"] == "2026-10-21 19:19"
        assert event_preview["preview_reference"] == "2222"
        maintenance_preview = previews["maintenance"]["data"][0]
        assert maintenance_preview["preview_status"] == maintenance_preview["preview_category"] == maintenance_preview["preview_system"] == ""
        assert maintenance_preview["preview_time"] == "2026-11-01 11:00 至 2026-11-02 18:00"
        assert maintenance_preview["preview_reference"] == "123"
        assert get(c,record)["snapshot"]["supplemental"] == modules
    assert sorted(calls) == [("events",day,"morning"),("maintenance",day,"morning")]


def test_jira_events_keep_details_but_send_only_the_selected_fields(monkeypatch, tmp_path):
    event = {"jiraKey": "INC-TEST-1", "level": "故障告警", "startTime": "2026-10-30 17:06:17",
             "sprojectKey": "DASP", "status": "事件恢复", "description": "<p>示例磁盘读延迟已恢复。</p>",
             "summary": "DETAIL-ONLY-SUMMARY", "ip/microservice": "DETAIL-ONLY-HOST", "eventSource": "DETAIL-ONLY-SOURCE"}
    rows = [event, dict(event, status="待跟进"), {"jiraKey": "INC-TEST-3", "description": None},
            dict(event, jiraKey="INC-TEST-4")]
    monkeypatch.setattr(site_adapters, "collect_alert_events", lambda day, handover: rows)
    with TestClient(production_app(Settings(runtime_mode="production", database=tmp_path/"events.sqlite3"))) as c:
        record = create(c, handover="evening", scenario="sample")
        saved = get(c, record)["snapshot"]["supplemental"]["alert_events"]
        assert saved["status"] == "ok"
        assert [r["jiraKey"] for r in saved["data"]] == [r["jiraKey"] for r in rows]
        assert saved["data"][0]["summary"] == event["summary"]
        assert saved["data"][0]["ip/microservice"] == event["ip/microservice"]
        assert saved["data"][0]["eventSource"] == event["eventSource"]
        assert saved["data"][0]["description"] == "示例磁盘读延迟已恢复。"
        assert saved["data"][0]["push_lines"] == [
            "事件单号：INC-TEST-1｜发生时间：2026-10-30 17:06:17",
            "事件类型：故障告警｜系统：DASP｜状态：事件恢复",
        ]
        notice = record["notice"].split("【生产事件】\n", 1)[1].split("\n\n", 1)[0]
        expected = ["共 4 条"]
        for row in saved["data"][:3]:
            expected.extend(row["push_lines"])
        assert notice.splitlines() == expected + ["另有 1 条，见平台。"]
        assert "DETAIL-ONLY" not in notice and "INC-TEST-4" not in notice
        assert "系统：未提供" in notice and "描述：" not in notice
        saved["data"][0]["push_lines"].append("描述：旧快照的事件描述。")
        assert info_notice_lines({"alert_events": saved})[2:] == notice.splitlines()
        summary = c.get("/api/handovers/"+record["id"]+"/summary").json()
        group = summary["summary"]["groups"]["alert_events"]
        assert group["total"] == 1 and group["record_total"] == 4
        previews = summary["snapshot"]["supplemental"]["alert_events"]
        assert previews["row_count"] == 4 and len(previews["data"]) == 2
        preview = previews["data"][0]
        assert preview["preview_status"] == "事件恢复"
        assert preview["preview_category"] == "故障告警"
        assert preview["preview_time"] == "2026-10-30 17:06"
        assert preview["preview_reference"] == "INC-TEST-1"
        assert preview["preview_system"] == "DASP"


def test_unconfigured_source_is_distinct_from_empty_result_and_error(monkeypatch):
    monkeypatch.delattr(site_adapters,"collect_maintenance")
    monkeypatch.setattr(site_adapters,"collect_alert_events",lambda *args: [])
    sources = collect_supplemental("production",date(2026,11,3),"evening")
    assert sources["maintenance"]["status"] == "unconfigured"
    assert sources["alert_events"]["status"] == "ok" and sources["alert_events"]["data"] == []
    monkeypatch.setattr(site_adapters,"collect_alert_events",lambda *args: [{"eventContent": []}])
    assert collect_supplemental("production",date(2026,11,3),"evening")["alert_events"]["status"] == "error"
    assert validate_info("maintenance",[]) == []
    assert event_title("CPU > 90%") == "CPU > 90%"
    assert event_title("长" * 40) == "长"*31 + "…"
    assert event_title("切换 &gt;happen_time(日期)") == "切换…"


def test_empty_and_failed_sources_both_require_ack_and_keep_their_outcome(monkeypatch, client):
    def collect(*args):
        data = demo_supplemental("evening")
        data["maintenance"]["data"] = []
        data["alert_events"] = unavailable("alert_events", "error")
        return data
    monkeypatch.setattr("backend.app.service.collect_supplemental",collect)
    pending = submit(client,create(client,handover="evening"))
    assert "本次无维护通告" in pending["notice"]
    assert "本次无生产事件" not in pending["notice"]
    pending = check_remaining(client, pending, skip=("maintenance", "alert_events"))
    for key in ("maintenance","alert_events"):
        assert action(client,pending,"/confirm",status=422)["error"]["code"] == "INCOMPLETE_CHECKS"
        pending = action(client,pending,"/checks/bulk",{"group":key,"item_ids":[key+"-review"],"checked":True})
    done = action(client,pending,"/confirm?compact=true")
    assert done["summary"]["groups"]["alert_events"]["request_status"] == "error"
    assert done["summary"]["groups"]["maintenance"]["request_status"] == "ok"
    assert done["checks"]["alert_events-review"] and done["checks"]["maintenance-review"]


def test_v3_snapshots_never_inherit_the_new_modules(client, monkeypatch):
    old = demo_supplemental("morning",legacy=True)
    assert set(effective_supplemental({"supplemental":old},"morning")) == {"online","batch"}
    with monkeypatch.context() as m:
        m.setattr("backend.app.service.collect_supplemental",lambda *args: old)
        before = submit(client,create(client))
    view = client.get("/api/handovers/"+before["id"]+"/summary").json()
    assert "maintenance" not in view["summary"]["groups"] and "【生产事件】" not in view["notice"]
    for item in before["items"]:
        before = action(client,before,"/checks",{"item_id":item["id"],"checked":True},method="PATCH")
    assert action(client,before,"/confirm")["phase"] == "CONFIRMED"


def test_eof_text_is_preserved_without_exposing_script_or_style():
    assert plain("CPU <pending") == "CPU <pending"
    assert plain("<p>CPU &lt; 90%</p>RAM &") == "CPU < 90%\nRAM &"
    assert plain("<b>可见</b><script>hidden") == "可见"
    assert plain("<style>hidden</style>剩余 &amp; 待核实") == "剩余 & 待核实"


def test_structured_previews_bound_fields_and_keep_maintenance_status_uninterpreted():
    row = validate_info("maintenance", [{"informTitle": "窗口", "informId": 7, "status": 0, "reviewStatus": 1,
                                        "startTime": "2026-11-05 01:00:00", "endTime": "2026-11-05 03:00:00"}])[0]
    preview = overview_preview("maintenance", row)
    assert preview["preview_time"] == "2026-11-05 01:00 至 03:00"
    assert preview["preview_meta"] == "2026-11-05 01:00 至 2026-11-05 03:00"
    assert preview["preview_reference"] == "7"
    assert preview["preview_status"] == preview["preview_category"] == preview["preview_system"] == ""
    assert row["status"] == "0" and row["reviewStatus"] == "1"
    row = validate_info("alert_events", [{key: "长" * 200 for key in
                                         ("jiraKey", "level", "status", "sprojectKey", "startTime")}])[0]
    preview = overview_preview("alert_events", row)
    for field, limit in (("status", 32), ("category", 32), ("time", 80), ("reference", 64), ("system", 48)):
        assert len(preview["preview_" + field]) <= limit
        assert preview["preview_" + field].endswith("…")


def test_summary_uses_short_previews_and_versioned_details_keep_full_fields(tmp_path, monkeypatch):
    description = "Q" * 1000000 + " CPU <pending"
    events = [{"jiraKey":"INC-"+str(i), "description":description if i==0 else "tail"} for i in range(4)]
    maintenance = [{"informTitle":"窗口", "informContent":"FULL-MAINTENANCE"}]
    monkeypatch.setattr(site_adapters, "collect_alert_events", lambda *args: events)
    monkeypatch.setattr(site_adapters, "collect_maintenance", lambda *args: maintenance)
    with TestClient(production_app(Settings(runtime_mode="production", database=tmp_path/"details.sqlite3"))) as c:
        r = create(c, handover="evening", scenario="sample")
        base = "/api/handovers/" + r["id"]
        summary = c.get(base+"/summary")
        assert summary.status_code == 200
        assert len(summary.text.encode("utf-8")) < 50000 and "FULL-MAINTENANCE" not in summary.text
        module = summary.json()["snapshot"]["supplemental"]["alert_events"]
        assert module["row_count"] == 4 and len(module["data"]) == 2
        assert all(set(row) == {"summary_line", "preview_title", "preview_meta", "preview_detail", "preview_status",
                                "preview_category", "preview_time", "preview_reference", "preview_system"} for row in module["data"])
        assert len(module["data"][0]["preview_title"]) <= 80
        assert module["data"][0]["preview_title"].startswith("Q")
        assert "INC-0" in module["data"][0]["preview_meta"]
        old = base + "/versions/1?info=alert_events"
        assert c.get(old).json()["data"][0]["description"] == description
        assert c.get(base+"/versions/1?info=maintenance").json()["data"][0]["informContent"] == "FULL-MAINTENANCE"
        assert c.get(base+"/versions/1?info=invalid").status_code == 422
        assert c.get(base+"/versions/999?info=alert_events").status_code == 404
        events.clear()
        updated = action(c, r, "/recollect?compact=true")
        assert updated["snapshot"]["supplemental"]["alert_events"]["data"] == []
        assert c.get(base+"/versions/2?info=alert_events").json()["data"] == []
        assert c.get(old).json()["data"][0]["description"] == description
