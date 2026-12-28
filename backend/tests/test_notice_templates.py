from copy import deepcopy

import pytest
from backend.tests.client import TestClient

from backend.app import domain
from backend.app.config import Settings
from backend.app.integrations.collection import GROUPS
from backend.app.main import create_app
from backend.tests.test_handover_api import check_remaining, historical_rejection, action, create, submit


@pytest.fixture
def client(tmp_path):
    with TestClient(create_app(Settings(database=tmp_path / "notice.sqlite3", environment="test"))) as client:
        yield client


def assert_business_heading(text, record):
    assert all(record["snapshot"]["fetched_at"] not in line for line in text.splitlines() if "确认时间：" not in line)
    assert "采集时间" not in text and "数据版本" not in text
    assert "第 {} 轮".format(record["round"]) not in text
    assert "V{}".format(record["revision"]) not in text
    assert "📅 2026年11月1日" in text
    assert "🕘 交接时段：" + domain.period(record) in text
    assert "👤 交班人：" in text and "👤 接班人：" in text
    assert "发送状态以回执为准" not in text


@pytest.mark.parametrize("handover,label", [("morning", "早上交接"), ("evening", "晚上交接")])
def test_handover_template_has_business_heading_without_verification_instructions(client, handover, label):
    record = create(client, handover=handover, scenario="sample")
    text = record["notice"]
    assert text.startswith("【OPS运维团队值班交接简报】\n各位领导、同事：")
    assert "📅 2026年11月1日 · " + label in text
    assert_business_heading(text, record)
    assert "📌 待接班确认" in text
    assert "【接班核对】" not in text and "如有异议" not in text
    assert "未发送企业微信" not in domain.notice(record, "wecom-unconfigured")
    assert "演示数据，仅供流程预览。" in text and "模拟推送 · 未发送企业微信。" in text
    assert "应急事件统计" not in text and "交易监控工具" not in text and "成功率" not in text


@pytest.mark.parametrize("statuses,closed", [(["已关闭", "新建", "处理中"], 1), (["已关闭", None, "", "  "], 1),
                                            (["已关闭", " 已关闭 "], 2), ([], 0)])
def test_alert_notice_only_counts_explicitly_closed_statuses(client, statuses, closed):
    record = create(client)
    record["snapshot"]["raw"]["alerts"] = [{"status": value} for value in statuses]
    text = domain.notice(record, "wecom")
    assert "告警总数：{} 条".format(len(statuses)) in text
    assert "✅ 已关闭：{} 条".format(closed) in text
    assert "⚠️ 未关闭或待核实：{} 条".format(len(statuses) - closed) in text
    assert "未关闭：" not in text


@pytest.mark.parametrize("scenario,inspection", [("empty", "✅ 巡检正常，本次无异常。"),
                                                 ("failed", "⚠️ 巡检数据获取失败，待核实。")])
def test_empty_and_failed_core_data_are_distinct(client, scenario, inspection):
    text = create(client, scenario=scenario)["notice"]
    assert inspection in text
    if scenario == "failed":
        assert "⚠️ 告警数据获取失败，待核实。" in text
        assert "告警总数：0" not in text and "待办共 0" not in text


def test_inspection_notice_keeps_identity_and_reason_but_omits_source_log(client):
    record = create(client, scenario="sample")
    item = next(item for item in record["exception_items"] if item["group"] == "inspection")
    first_row = record["snapshot"]["raw"]["inspection"][0]
    saved = action(client, record, "", {"exception_reasons": {item["id"]: "上游响应较慢"}}, method="PATCH")
    section = saved["notice"].split("【北极星巡检情况】", 1)[1].split("【告警大屏监控】", 1)[0]
    assert all(str(first_row[key]) in section for key in ("system", "rule_name", "region"))
    assert "巡检结果：" not in section and "巡检时间：" not in section
    assert domain.plain(first_row["check_result"]) not in section and first_row["check_time"] not in section
    assert "异常原因：上游响应较慢" in section and saved["notice"].count("上游响应较慢") == 1
    assert "<font" not in section and "请在平台查看异常详情" not in section


def change_section(record):
    text = domain.notice(record, "wecom")
    return text[text.index("【变更交接】"):text.index("【待办与跟进】")].strip()


def test_changes_are_evening_only_and_merge_zero_groups(client):
    # V5.2 includes changes in BOTH morning and evening handovers (B1) and merges zero groups.
    morning = create(client, handover="morning")
    assert "【变更交接】" in morning["notice"]
    evening = create(client, handover="evening")
    assert change_section(evening).splitlines() == [
        "【变更交接】共 0 条",
        "📋 预审/审批 0 条｜⏳ 待实施 0 条｜🔄 实施中 0 条｜✅ 已完成 0 条｜📌 其他 0 条",
    ]
    failed = create(client, handover="evening", scenario="failed")
    assert change_section(failed) == "【变更交接】\n⚠️ 变更数据获取失败，待核实。"


def test_changes_compactly_count_systems_within_each_group(client):
    record = create(client, handover="evening")
    record["snapshot"]["raw"]["changes"] = {
        "preAuditList": [{"system": "LDP"}, {"system": " DASP "}, {"system": "DASP"}],
        "todoCountList": [{"system": "RTDW"}, {"system": "DPS"}, {"system": "LCP"}],
        "doingList": [], "finishedList": [],
        "elseList": [{"system": "AUTH", "orderStatus": "取消"}],
        "preAuditListCount": 999,
    }
    before = deepcopy(record)
    assert change_section(record).splitlines() == [
        "【变更交接】共 7 条",
        "📋 预审/审批 3 条：DASP×2、LDP×1｜自动化占比：待核实",
        "⏳ 待实施 3 条：DPS×1、LCP×1、RTDW×1｜自动化占比：待核实",
        "📌 其他 1 条：AUTH×1（取消）｜自动化占比：待核实",
        "🔄 实施中 0 条｜✅ 已完成 0 条",
    ]
    assert record == before


def test_changes_keep_systems_separate_by_group_and_preserve_mixed_other_statuses(client):
    record = create(client, handover="evening")
    record["snapshot"]["raw"]["changes"] = {
        "preAuditList": [],
        "todoCountList": [{"system": "AUTH"}, {"system": "AUTH"}, {"system": ""}],
        "doingList": [{"system": "AUTH"}, {"system": None}, {}],
        "finishedList": [],
        "elseList": [{"system": "AUTH", "orderStatus": "取消"},
                     {"system": " AUTH ", "orderStatus": " 取消 "},
                     {"system": "AUTH", "orderStatus": "挂起"}, {"system": "AUTH"},
                     {"system": "  ", "orderStatus": "  "}],
    }
    assert change_section(record).splitlines() == [
        "【变更交接】共 11 条",
        "⏳ 待实施 3 条：AUTH×2、系统未提供×1｜自动化占比：待核实",
        "🔄 实施中 3 条：系统未提供×2、AUTH×1｜自动化占比：待核实",
        "📌 其他 5 条：AUTH×4（取消×2、挂起×1、状态未提供×1）、系统未提供×1（状态未提供）｜自动化占比：待核实",
        "📋 预审/审批 0 条｜✅ 已完成 0 条",
    ]


def test_changes_keep_all_systems_on_one_line_per_nonempty_group(client):
    record = create(client, handover="evening")
    values = {group: [] for group, _ in GROUPS}
    values["doingList"] = [{"system": "SYS-{:02d}".format(i)} for i in range(12)]
    values["finishedList"] = [{"system": "系统\n甲"}, {"system": "系统 甲"}]
    record["snapshot"]["raw"]["changes"] = values
    lines = change_section(record).splitlines()
    assert len(lines) == 4
    assert lines[0] == "【变更交接】共 14 条"
    assert lines[1] == "🔄 实施中 12 条：" + "、".join("SYS-{:02d}×1".format(i) for i in range(12)) + "｜自动化占比：待核实"
    assert lines[2] == "✅ 已完成 2 条：系统 甲×2｜自动化占比：待核实"


def test_production_notice_uses_actual_online_systems_and_has_no_generic_placeholders(client):
    record = create(client)
    snapshot = record["snapshot"]
    snapshot.update(runtime_mode="production", source="upstream")
    snapshot["supplemental"] = {
        "online": {"status": "ok", "source": "upstream", "data": [
            {"code": "ONE", "name": "业务甲", "east": 0, "west": 100, "autoSwitch": True},
            {"code": "TWO", "name": "业务乙", "east": 75.25, "west": 24.75, "autoSwitch": False},
            {"code": "THREE", "name": "业务丙", "east": None, "west": None, "autoSwitch": None},
        ]},
        "batch": {"status": "ok", "source": "upstream", "data": [
            {"system": "业务甲", "region": "甲机房", "is_abnormal": False, "job_remains": 3, "ignore_detail": ""},
        ]},
    }
    before = deepcopy(record)
    text = domain.notice(record, "wecom")
    assert "ONE：机房A 0% / 机房B 100%" in text
    assert "TWO：机房A 75.25% / 机房B 24.75%" in text
    assert "THREE：机房A 未提供 / 机房B 未提供" in text
    assert "自动切换：已关闭 TWO；待核实 THREE" in text
    for value in ("授权系统", "账户系统", "支付平台", "成功率", "应急事件", "发送状态以回执", "演示", "未发送"):
        assert value not in text
    assert record == before


@pytest.mark.parametrize("handover,label", [("morning", "早上交接"), ("evening", "晚上交接")])
@pytest.mark.parametrize("annotated", [False, True])
def test_confirmed_notice_has_four_lines_and_uses_selected_receiver(client, handover, label, annotated):
    draft = create(client, handover=handover, scenario="sample")
    side = draft["snapshot"]["duty"]["incoming"]
    person = next(person for person in side["members"] if person != side["person"])
    draft = action(client, draft, "", {"picks": {"incoming": domain.member_key(person)}}, method="PATCH")
    pending = submit(client, draft)
    checked = check_remaining(client, pending)
    item_id = checked["items"][0]["id"]
    if annotated:
        checked = action(client, checked, "/checks", {"item_id": item_id, "note": "接班后继续跟进"}, method="PATCH")
    confirmed = action(client, checked, "/confirm")
    expected = "\n".join(["【OPS运维团队交接确认通知】", "📅 2026年11月1日 · " + label,
                          "👤 接班人：" + person["userName"], "✅ 本次接班已确认"])
    assert confirmed["notice"] == confirmed["notice_generated"] == expected
    if annotated:
        assert confirmed["round_history"][0]["notes"][item_id] == "接班后继续跟进"


def test_rejection_and_resubmission_keep_full_reason_without_template_metadata(client):
    record = submit(client, create(client))
    reason = "请补充说明。\n" + "退回原因须完整保留。" * 50
    rejected = historical_rejection(client, record, reason, category="信息不完整")
    assert rejected["notice"].startswith("【OPS运维团队交接退回通知】")
    assert_business_heading(rejected["notice"], rejected)
    assert reason in rejected["notice"]
    resubmitted = action(client, rejected, "/submit")
    assert "交接已重新提交，请以本次通知为准并重新核对。" in resubmitted["notice"]
    assert_business_heading(resubmitted["notice"], resubmitted)
