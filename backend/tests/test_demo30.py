from datetime import date
from uuid import uuid4

from backend.app.config import PROJECT
from backend.app.integrations.collection import FILES, GROUPS, SampleCollector, collect_snapshot, valid_source
from backend.app.integrations.duty import SampleDutyProvider, handover_duty
from backend.app.models import CreateHandover


DATA = PROJECT / "data"
DAY = date(2026, 10, 29)


def demo_rows(key):
    return SampleCollector(DATA).collect(key, DAY, "evening", "demo30")


def test_demo30_is_a_separate_fixed_valid_thirty_row_scenario():
    originals = {name: (DATA / name).read_bytes() for name in FILES.values()}
    for key in FILES:
        value = demo_rows(key)
        assert valid_source(key, value)
        assert value == demo_rows(key)
        if key == "changes":
            assert sum(len(value[group]) for group, _ in GROUPS) == 30
            assert all(value[group + "Count"] == len(value[group]) == 6 for group, _ in GROUPS)
        else:
            assert len(value) == 30
        assert value != SampleCollector(DATA).collect(key, DAY, "evening", "sample")
    assert originals == {name: (DATA / name).read_bytes() for name in FILES.values()}


def test_demo30_identifiers_and_simulation_markers_are_unambiguous():
    inspections, alerts, todos = (demo_rows(key) for key in ("inspection", "alerts", "todos"))
    changes = [row for group, _ in GROUPS for row in demo_rows("changes")[group]]
    for records, field in [(inspections, "rule_name"), (alerts, "alertKey"), (todos, "jira_key"), (changes, "orderId")]:
        assert len({row[field] for row in records}) == 30
        assert all("【联调模拟】" in row[field] for row in records)
    for records, field in [(inspections, "check_result"), (alerts, "summary"), (todos, "handover_content")]:
        assert all("【联调模拟】" in row[field] for row in records)
        assert any(len(row[field]) > 1500 for row in records)
    assert {row["assignee"] for row in todos} == {"张三", "李四", "王五", "赵六"}
    assert {row["handover_by"] for row in todos} == {"张三", "李四", "王五"}
    assert {row["beater"] for row in changes} == {"张三", "李四", "王五"}
    assert {row["executer"] for row in changes} == {"张三", "李四", "王五", "赵六"}


def test_demo30_covers_multiple_systems_and_unknown_alert_states():
    alerts = demo_rows("alerts")
    assert {row["status"] for row in alerts} == {"已关闭", "未关闭", "模拟未知状态", ""}
    assert len({row["level"] for row in alerts}) == 3
    assert len({row["sproject"] for row in alerts}) == 6
    assert {row["createTime"][:10] for row in alerts} == {"2026-10-29"}


def test_demo30_reuses_original_duty_and_labels_collected_data():
    provider = SampleDutyProvider(DATA)
    for handover in ("morning", "evening"):
        assert handover_duty(provider, handover, DAY, "demo30") == handover_duty(provider, handover, DAY, "sample")
    snapshot = collect_snapshot(SampleCollector(DATA), provider, DAY, "evening", "demo30")
    assert all(request["status"] == "ok" for request in snapshot["requests"])
    assert all("30 条联调模拟" in request["message"] for request in snapshot["requests"] if request["key"] != "duty")
    assert CreateHandover(request_id=uuid4(), handover="evening", scenario="demo30").scenario == "demo30"
    assert CreateHandover(request_id=uuid4(), handover="evening").scenario == "sample"
