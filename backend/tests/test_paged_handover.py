from pathlib import Path
import pytest
from backend.tests.client import TestClient

from backend.app.config import Settings
from backend.app.integrations.collection import GROUPS
from backend.app.main import create_app

from backend.tests.test_handover_api import check_remaining, historical_rejection, action, create, get, manual, submit


class ThirtyCollector:
    source = "sample"

    def collect(self, key, day, handover, scenario):
        if key == "alerts":
            return [{"alertKey": f"ALERT-{index:02}", "sproject": "ORDER" if index % 2 else "USER",
                     "status": ["已关闭", "处理中", "新状态"][index % 3], "level": "严重" if index % 2 else "警告",
                     "createTime": f"2026-10-29 12:{index:02}:00", "summary": f"告警内容 {index:02}"}
                    for index in range(30)]
        if key == "inspection":
            return [{"system": "ORDER", "rule_name": f"巡检 {index}", "analyse_status": "异常",
                     "check_time": "2026-10-29 12:00:00", "check_result": "<p>需处理</p>"} for index in range(30)]
        if key == "todos":
            return [{"jira_key": f"TASK-{index:02}", "jira_status": "待办", "handover_content": f"待办详情 {index:02}",
                     "handover_time": "2026-10-29 12:00:00", "assignee": "测试经办人"} for index in range(30)]
        return {group: [] for group, _ in GROUPS}


@pytest.fixture
def client(tmp_path: Path):
    with TestClient(create_app(Settings(database=tmp_path / "paged.sqlite3", environment="test"), collector=ThirtyCollector())) as client:
        yield client


def page(client, record, **params):
    response = client.get(f"/api/handovers/{record['id']}/items", params={"revision": record["revision"], **params})
    assert response.status_code == 200, response.text
    return response.json()


def test_pages_are_disjoint_and_filter_counts_cover_all_records(client):
    record = create(client, scenario="sample")
    first = page(client, record, group="alerts", page_size=20)
    second = page(client, record, group="alerts", page=2, page_size=20)
    assert (first["total"], first["group_total"], len(first["items"]), len(second["items"])) == (30, 30, 20, 10)
    assert not {row["id"] for row in first["items"]} & {row["id"] for row in second["items"]}
    assert all(row["status"] != "已关闭" for row in first["items"])
    assert first["facets"]["statuses"] == sorted(["已关闭", "处理中", "新状态"])
    assert len(page(client, record, group="alerts", page_size=50)["items"]) == 30
    assert len(page(client, record, group="alerts", page_size=100)["items"]) == 30
    filtered = page(client, record, group="alerts", system="ORDER", status="新状态", level="严重")
    assert (filtered["total"], filtered["group_total"], filtered["progress"]["total"]) == (5, 30, 94)
    assert all(row["system"] == "ORDER" and row["status"] == "新状态" for row in filtered["items"])
    searched = page(client, record, group="alerts", q="alert-29")
    assert searched["total"] == 1 and searched["items"][0]["reference"] == "ALERT-29"
    ordered = page(client, record, group="alerts", sort="time_desc")
    assert ordered["items"][0]["reference"] == "ALERT-29"


def test_mixed_time_values_sort_as_readable_source_text_without_guessing_units(tmp_path):
    class Collector(ThirtyCollector):
        def collect(self, key, day, handover, scenario):
            if key == "alerts":
                return [{"alertKey": str(index), "createTime": value}
                        for index, value in enumerate([1700000000000, " 2026-11-05 10:00:00 ", None, 0])]
            return super().collect(key, day, handover, scenario)
    with TestClient(create_app(Settings(database=tmp_path / "mixed-time.sqlite3", environment="test"), collector=Collector())) as c:
        record = create(c, scenario="sample")
        ascending = page(c, record, group="alerts", sort="time_asc")["items"]
        assert [item["time"] for item in ascending] == ["", "0", "1700000000000", "2026-11-05 10:00:00"]
        assert [item["time"] for item in page(c, record, group="alerts", sort="time_desc")["items"]] == [item["time"] for item in reversed(ascending)]
        assert record["snapshot"]["raw"]["alerts"][0]["createTime"] == 1700000000000


def test_revision_is_required_and_old_pages_cannot_mix_snapshots(client):
    record = create(client)
    base = f"/api/handovers/{record['id']}/items"
    assert client.get(base).status_code == 422
    assert client.get(base, params={"revision": 1, "page_size": 25}).status_code == 422
    assert client.get(base, params={"revision": 1, "page": 0}).status_code == 422
    updated = action(client, record, "/recollect")
    response = client.get(base, params={"revision": record["revision"]})
    assert response.status_code == 409 and response.json()["error"]["code"] == "STALE_REVISION"
    assert page(client, updated)["revision"] == updated["revision"]



@pytest.mark.parametrize("group", ["inspection", "all"])
def test_inspection_bulk_only_updates_selected_rows_and_preserves_notes(client, group):
    record = submit(client, create(client))
    first = page(client, record, group="inspection", page_size=20)
    assert len(first["items"]) == 20 and all(item["bad"] for item in first["items"])
    wanted = [item["id"] for item in first["items"]]
    record = action(client, record, "/checks", {"item_id": wanted[0], "note": "已查看巡检详情"}, method="PATCH")
    compact = action(client, record, "/checks/bulk?compact=true", {"group": group, "item_ids": wanted, "checked": True})
    assert compact["checks"] == {item_id: True for item_id in wanted}
    assert compact["progress"]["groups"]["inspection"] == {"total": 30, "checked": 20}
    assert compact["progress"]["checked"] == 20
    action(client, record, "/checks/bulk", {"group": group, "item_ids": wanted, "checked": True}, status=409)
    record = get(client, record)
    assert record["notes"][wanted[0]] == "已查看巡检详情"
    assert all(not item["checked"] for item in page(client, record, group="inspection", page=2)["items"])
    action(client, record, "/confirm", status=422)
    action(client, record, "/checks/bulk", {"group": "alerts", "item_ids": wanted, "checked": True}, status=422)
    action(client, record, "/checks/bulk", {"group": group, "item_ids": wanted[:1] * 2, "checked": True}, status=422)
    record = action(client, record, "/checks/bulk", {"group": group, "item_ids": wanted[:2], "checked": False})
    assert all(record["checks"][item_id] is False for item_id in wanted[:2])
    assert all(record["checks"][item_id] is True for item_id in wanted[2:])
    assert page(client, record, group="inspection")["progress"]["groups"]["inspection"]["checked"] == 18
    assert record["notes"][wanted[0]] == "已查看巡检详情"


def test_selected_bulk_is_scoped_and_global_confirmation_stays_incomplete(client):
    record = submit(client, create(client))
    first = page(client, record, group="alerts", page_size=20)
    wanted = [item["id"] for item in first["items"]]
    compact = action(client, record, "/checks/bulk?compact=true", {"group": "alerts", "item_ids": wanted, "checked": True})
    assert set(compact) == {"id", "version", "revision", "checks", "notes", "progress"}
    assert compact["progress"]["checked"] == 20
    assert compact["progress"]["groups"]["alerts"] == {"total": 30, "checked": 20}
    unchecked = page(client, record, group="alerts", check_state="unchecked")
    assert unchecked["total"] == 10 and not any(item["id"] in wanted for item in unchecked["items"])
    record = get(client, record)
    action(client, record, "/confirm", status=422)
    action(client, record, "/checks/bulk", {"group": "todos", "item_ids": wanted[:1], "checked": True}, status=422)
    action(client, record, "/checks/bulk", {"group": "alerts", "item_ids": ["stale-id"], "checked": True}, status=422)
    compact = action(client, record, "/checks?compact=true", {"item_id": wanted[0], "note": "跨页保存批注"}, method="PATCH")
    assert compact["checks"] == {wanted[0]: True}
    assert compact["notes"] == {wanted[0]: "跨页保存批注"}
    assert compact["notes"][wanted[0]] == "跨页保存批注"
    annotated = page(client, record, group="alerts", check_state="annotated")
    assert annotated["total"] == 1 and annotated["items"][0]["note"] == "跨页保存批注"
    assert page(client, record, group="alerts", page=2)["progress"]["checked"] == 20


def test_summary_excludes_full_snapshots_and_archived_round_is_loaded_separately(client):
    record = submit(client, create(client))
    record = historical_rejection(client, record, "补充说明")
    summary = client.get(f"/api/handovers/{record['id']}/summary").json()
    assert not {"raw", "items"} & summary["snapshot"].keys()
    assert not {"items", "events", "delivery_history"} & summary.keys()
    alerts = summary["summary"]["groups"]["alerts"]
    assert alerts["record_total"] == 30 and alerts["status_counts"]["新状态"] == 10
    assert summary["summary"]["total"] == 91
    archived = summary["round_history"][0]
    assert not {"snapshot", "items", "checks", "notes"} & archived.keys()
    detail = client.get(f"/api/handovers/{record['id']}/rounds/1").json()
    assert detail["rejection"]["reason"] == "补充说明" and len(detail["items"]) == 91
    assert client.get(f"/api/handovers/{record['id']}/rounds/99").status_code == 404


def test_todo_summary_has_one_bounded_preview_without_full_content(tmp_path):
    long_content = "<p>第一段 &amp; 内容</p><script>HIDDEN</script>\n" + "长内容 " * 400
    class Collector(ThirtyCollector):
        def collect(self, key, day, handover, scenario):
            if key == "todos":
                return [{"jira_key": "TASK-" + "长" * 120, "jira_status": "处理中", "system": "不能推测此字段",
                         "handover_content": long_content, "assignee": " 经办人\n" + "甲" * 100,
                         "handover_time": " 2026-11-05\n 10:00:00 "},
                        {"status": "0", "handover_content": "第二条"},
                        {"jira_key": "TASK-THIRD", "handover_content": "第三条正文"}]
            return super().collect(key, day, handover, scenario)
    with TestClient(create_app(Settings(database=tmp_path / "todo-preview.sqlite3", environment="test"), collector=Collector())) as c:
        record = create(c, scenario="sample")
        summary = c.get(f"/api/handovers/{record['id']}/summary").json()
        group = summary["summary"]["groups"]["todos"]
        assert group["record_total"] == 3 and len(group["preview"]) == 3
        first = group["preview"][0]
        assert set(first) == {"id", "title", "status", "system", "reference", "time", "time_label", "owner", "detail"}
        assert first["id"] == next(item["id"] for item in record["items"] if item["key"] == "todos")
        assert first["status"] == "处理中" and first["system"] == "未提供"
        assert first["time"] == "2026-11-05 10:00:00" and first["time_label"] == "交接时间"
        assert first["owner"].startswith("经办人 甲")
        assert first["detail"].startswith("第一段 & 内容 长内容") and "HIDDEN" not in first["detail"]
        for field, value in first.items():
            if field != "id":
                assert len(value) <= {"title": 100, "detail": 200}.get(field, 80)
                assert "\n" not in value
        assert record["snapshot"]["raw"]["todos"][0]["handover_content"] == long_content
        assert not {"raw", "items"} & summary["snapshot"].keys()


def test_manual_todo_preview_uses_owner_note_and_deadline(tmp_path):
    with TestClient(create_app(Settings(database=tmp_path / "manual-preview.sqlite3", environment="test"))) as c:
        record = create(c, scenario="empty")
        extra = dict(manual("手工 跟进"), owner="测试负责人", deadline="2026-11-06 08:00", note="<p>先核实</p>\n<p>再反馈</p>")
        record = action(c, record, "", {"manuals": [extra]}, method="PATCH")
        group = c.get(f"/api/handovers/{record['id']}/summary").json()["summary"]["groups"]["todos"]
        assert group["record_total"] == 1
        assert group["preview"] == [{"id": "manual-" + record["manuals"][0]["id"], "title": "手工 跟进",
                                      "status": "本班补充", "system": extra["sys"], "reference": "人工补充",
                                      "time": extra["deadline"], "time_label": "办理期限", "owner": "测试负责人",
                                      "detail": "先核实 再反馈"}]


@pytest.mark.parametrize("scenario,status", [("empty", "ok"), ("failed", "error")])
def test_empty_or_failed_todos_never_preview_the_ack_placeholder(tmp_path, scenario, status):
    with TestClient(create_app(Settings(database=tmp_path / "empty-preview.sqlite3", environment="test"))) as c:
        record = create(c, scenario=scenario)
        group = c.get(f"/api/handovers/{record['id']}/summary").json()["summary"]["groups"]["todos"]
        assert group["request_status"] == status
        assert group["record_total"] == 0 and group["total"] == 1
        assert group["preview"] == []


@pytest.mark.parametrize("suffix,compact", [("", False), ("?compact=false", False), ("?compact=true", True)])
@pytest.mark.parametrize("annotated", [False, True])
def test_confirm_response_can_be_compact_without_losing_saved_results(client, suffix, compact, annotated):
    record = submit(client, create(client))
    record = check_remaining(client, record)
    if annotated:
        record = action(client, record, "/checks", {"item_id": record["items"][0]["id"], "note": "已核实，继续跟进"}, method="PATCH")
    confirmed = action(client, record, "/confirm" + suffix)
    assert confirmed["phase"] == ("CONFIRMED_WITH_NOTE" if annotated else "CONFIRMED")
    assert confirmed["version"] == record["version"] + 1
    assert (confirmed["revision"], confirmed["round"]) == (record["revision"], record["round"])
    assert confirmed["checks"] == record["checks"] and confirmed["notes"] == record["notes"]
    assert confirmed["confirmed_at"] and confirmed["deadline"] is None
    assert confirmed["notice"].startswith("【OPS运维团队交接确认通知】")
    assert "已核实，继续跟进" not in confirmed["notice"]
    if compact:
        assert not {"raw", "items"} & confirmed["snapshot"].keys()
        assert not {"items", "events", "delivery_history"} & confirmed.keys()
        assert confirmed["summary"]["total"] == confirmed["summary"]["checked"] == 94
        assert confirmed["summary"]["annotated"] == int(annotated)
        assert all(group["checked"] == group["total"] == (1 if key in ("batch", "maintenance", "alert_events", "changes") else 30) for key, group in confirmed["summary"]["groups"].items())
        assert not {"snapshot", "items", "checks", "notes"} & confirmed["round_history"][0].keys()
    else:
        assert {"raw", "items"} <= confirmed["snapshot"].keys()
        assert {"items", "events", "delivery_history"} <= confirmed.keys()
        assert len(confirmed["round_history"][0]["items"]) == 94
    archive_response = client.get(f"/api/handovers/{record['id']}/rounds/{record['round']}")
    assert archive_response.status_code == 200
    archive = archive_response.json()
    assert archive["archive_reason"] == "confirmed" and archive["phase"] == confirmed["phase"]
    assert archive["snapshot"] == record["snapshot"] and archive["items"] == record["items"]
    assert archive["checks"] == record["checks"] and archive["notes"] == record["notes"]
    assert archive["confirmed_at"] == confirmed["confirmed_at"]
    assert get(client, confirmed)["notice"] == confirmed["notice"]


def test_compact_confirmation_still_rejects_incomplete_checks_and_stale_versions(client):
    pending = submit(client, create(client))
    error = action(client, pending, "/confirm?compact=true", status=422)
    assert error["error"]["code"] == "INCOMPLETE_CHECKS"
    assert get(client, pending)["version"] == pending["version"]
    checked = check_remaining(client, pending)
    error = action(client, pending, "/confirm?compact=true", status=409)
    assert error["error"]["code"] == "STALE_VERSION"
    saved = get(client, checked)
    assert saved["phase"] == "PENDING_CONFIRM" and saved["version"] == checked["version"]
    assert saved["round_history"] == [] and saved["confirmed_at"] is None


def test_activity_returns_events_and_parsed_receipts_without_full_snapshots(client):
    record = submit(client, create(client))
    record = historical_rejection(client, record, "补充说明")
    response = client.get(f"/api/handovers/{record['id']}/activity")
    assert response.status_code == 200
    activity = response.json()
    assert set(activity) == {"events", "delivery_history"}
    assert activity["events"] == record["events"]
    assert activity["delivery_history"] == record["delivery_history"]
    assert all(isinstance(delivery["receipt"], dict) for delivery in activity["delivery_history"])
    assert client.get("/api/handovers/missing/activity").status_code == 404


def test_brief_selection_is_limited_versioned_and_invalidated_on_recollect(client):
    record = create(client)
    assert "待办共 30 项，简报图片展示前 5 条摘要；完整清单见平台，全部事项均需核对承接。" in record["notice"]
    wanted = [item["id"] for item in record["items"] if item["key"] == "todos"][:5]
    selected = action(client, record, "", {"brief_item_ids": wanted, "manuals": [manual()]}, method="PATCH")
    assert selected["revision"] == 2 and selected["brief_item_ids"] == wanted
    assert "待办共 31 项，简报图片展示选定重点 5 项" in selected["notice"]
    snapshot = client.get(f"/api/handovers/{record['id']}/versions/2").json()
    assert snapshot["brief_item_ids"] == wanted
    action(client, selected, "", {"brief_item_ids": wanted + ["sixth"]}, method="PATCH", status=422)
    action(client, selected, "", {"brief_item_ids": [wanted[0], wanted[0]]}, method="PATCH", status=422)
    action(client, selected, "", {"brief_item_ids": ["missing"]}, method="PATCH", status=422)
    inspection = next(item["id"] for item in record["items"] if item["key"] == "inspection")
    action(client, selected, "", {"brief_item_ids": [inspection]}, method="PATCH", status=422)
    manual_id = "manual-" + selected["manuals"][0]["id"]
    selected = action(client, selected, "", {"brief_item_ids": wanted[:4] + [manual_id], "manuals": selected["manuals"]}, method="PATCH")
    recollected = action(client, selected, "/recollect")
    assert recollected["brief_item_ids"] == [manual_id]
    # Omitted selection preserves still-valid IDs; deleting a manual prunes its selection.
    updated = action(client, recollected, "", {"manuals": recollected["manuals"], "advice_state": "ignore"}, method="PATCH")
    assert updated["brief_item_ids"] == [manual_id]
    deleted = action(client, updated, "", {"manuals": []}, method="PATCH")
    assert deleted["brief_item_ids"] == []


def test_actual_demo30_filters_and_full_confirmation(tmp_path):
    with TestClient(create_app(Settings(database=tmp_path / "actual-demo30.sqlite3", environment="test"))) as client:
        record = submit(client, create(client, handover="evening", scenario="demo30", day="2026-10-29"))
        summary = client.get(f"/api/handovers/{record['id']}/summary").json()["summary"]
        assert summary["total"] == 130
        assert summary["groups"]["rights"]["record_total"] == 7
        assert summary["groups"]["maintenance"]["record_total"] == 0
        assert all(group["record_total"] == (1 if key in ("batch", "alert_events") else 30)
                   for key, group in summary["groups"].items() if key not in ("rights", "maintenance"))
        statuses = summary["groups"]["alerts"]["status_counts"]
        assert set(statuses) == {"已关闭", "未关闭", "模拟未知状态", "未提供"}
        assert sum(statuses.values()) == 30
        for status, count in statuses.items():
            filtered = page(client, record, group="alerts", status=status)
            assert filtered["total"] == count and filtered["group_total"] == 30
            assert filtered["progress"]["total"] == 130
        chosen = [item["id"] for item in page(client, record, group="alerts")["items"]]
        record = action(client, record, "/checks/bulk?compact=true", {"group": "alerts", "item_ids": chosen, "checked": True})
        action(client, record, "/confirm", status=422)
        assert page(client, record, group="alerts", check_state="unchecked")["total"] == 10
        for key in ("alerts", "changes", "todos"):
            remaining = page(client, record, group=key, page_size=50, check_state="unchecked")["items"]
            record = action(client, record, "/checks/bulk?compact=true", {"group": key, "item_ids": [item["id"] for item in remaining], "checked": True})
        assert record["progress"]["checked"] == 90
        action(client, record, "/confirm", status=422)
        inspection_items = page(client, record, group="inspection", page_size=50)["items"]
        for item in inspection_items:
            record = action(client, record, "/checks?compact=true", {"item_id": item["id"], "checked": True}, method="PATCH")
        record = action(client, record, "/checks?compact=true", {"item_id": inspection_items[-1]["id"], "note": "模拟核对已完成"}, method="PATCH")
        assert record["progress"]["checked"] == 120
        assert action(client, record, "/confirm", status=422)["error"]["code"] == "INCOMPLETE_CHECKS"
        assert [item["id"] for item in page(client, record, group="batch")["items"]] == ["batch-review"]
        record = action(client, record, "/checks/bulk?compact=true", {"group": "batch", "item_ids": ["batch-review"], "checked": True})
        for key in ("maintenance", "alert_events"):
            assert action(client, record, "/confirm", status=422)["error"]["code"] == "INCOMPLETE_CHECKS"
            record = action(client, record, "/checks/bulk?compact=true", {"group": key, "item_ids": [key+"-review"], "checked": True})
        rights = page(client, record, group="rights")["items"]
        for item in rights:
            assert action(client, record, "/confirm", status=422)["error"]["code"] == "INCOMPLETE_CHECKS"
            record = action(client, record, "/checks", {"item_id": item["id"], "checked": True}, method="PATCH")
        record = action(client, record, "/confirm")
        assert record["phase"] == "CONFIRMED_WITH_NOTE"
        assert len(record["round_history"][0]["items"]) == 130


def test_history_counts_match_required_items_for_manuals_and_demo30(tmp_path):
    with TestClient(create_app(Settings(database=tmp_path / "history-counts.sqlite3", environment="test"))) as client:
        empty = create(client, scenario="empty")
        empty = action(client, empty, "", {"manuals": [manual("第一条"), manual("第二条")]}, method="PATCH")
        demo = create(client, handover="evening", scenario="demo30")
        for record, total in ((empty, 5), (demo, 120)):
            record = submit(client, record)
            item_id = next(item["id"] for item in record["items"] if item["key"] == "todos")
            record = action(client, record, "/checks", {"item_id": item_id, "checked": True, "note": "历史计数批注"}, method="PATCH")
            record = historical_rejection(client, record, "保留核对计数")
            listed = next(item for item in client.get("/api/handovers").json() if item["id"] == record["id"])
            archived = client.get(f"/api/handovers/{record['id']}/summary").json()["round_history"][0]
            for metadata in (listed, archived):
                assert metadata["round"] == 1
                assert {key: metadata[key] for key in ("checked", "total", "annotated")} == {"checked": 1, "total": total, "annotated": 1}
                assert not {"snapshot", "body", "items", "checks", "notes"} & metadata.keys()


def test_retired_reject_route_cannot_change_a_pending_handover(client):
    # V5.2 restores controlled /reject with mandatory category & detailed reason (D4); invalid short/missing payload still rejected.
    record = submit(client, create(client))
    response = client.post("/api/handovers/" + record["id"] + "/reject",
                           json={"expected_version": record["version"], "reason": "test"})
    assert response.status_code == 422
    saved = get(client, record)
    assert (saved["phase"], saved["version"]) == ("PENDING_CONFIRM", record["version"])


@pytest.mark.parametrize("status", ["unconfigured", "no_data", "error"])
def test_unavailable_batch_acknowledgment_does_not_claim_normal_data(client, monkeypatch, status):
    from backend.app.integrations.supplemental import demo_supplemental, unavailable
    def supplemental(mode, day, handover):
        return dict(demo_supplemental(handover), batch=unavailable("batch", status))
    monkeypatch.setattr("backend.app.service.collect_supplemental", supplemental)
    pending = submit(client, create(client))
    summary = client.get("/api/handovers/" + pending["id"] + "/summary").json()["summary"]
    batch = summary["groups"]["batch"]
    assert (batch["total"], batch["checked"], batch["record_total"], batch["request_status"]) == (1, 0, 0, status)
    remaining = [item["id"] for item in pending["items"] if item["key"] != "batch"]
    pending = action(client, pending, "/checks/bulk", {"group": "all", "item_ids": remaining, "checked": True})
    assert action(client, pending, "/confirm", status=422)["error"]["code"] == "INCOMPLETE_CHECKS"
    pending = action(client, pending, "/checks/bulk", {"group": "batch", "item_ids": ["batch-review"], "checked": True})
    confirmed = action(client, pending, "/confirm")
    assert confirmed["checks"]["batch-review"] is True
    assert confirmed["snapshot"]["supplemental"]["batch"]["status"] == status


@pytest.mark.parametrize("handover", ["morning", "evening"])
def test_bulk_requires_explicit_current_ids_and_leaves_prior_checks_intact(client, handover):
    record = submit(client, create(client, handover=handover))
    first = record["items"][0]["id"]
    record = action(client, record, "/checks/bulk", {"group":"all", "item_ids":[first], "checked":True})
    for checked in (True, False):
        for fields in ({}, {"item_ids":None}, {"item_ids":[]}, {"item_ids":[first, first]},
                       {"item_ids":[first, "invalid-id"]}):
            action(client, record, "/checks/bulk", {"group":"all", "checked":checked, **fields}, status=422)
    after = get(client, record)
    assert (after["version"], after["checks"]) == (record["version"], {first:True})
    assert action(client, after, "/confirm", status=422)["error"]["code"] == "INCOMPLETE_CHECKS"
