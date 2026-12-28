from copy import deepcopy
from datetime import date

import pytest
from backend.tests.client import TestClient

from backend import site_adapters
from backend.app.config import Settings
from backend.app.errors import IntegrationNoData
from backend.app.integrations.supplemental import (collect_supplemental, effective_supplemental, notice_lines,
                                                  parse_batch_abnormal_detail, validate_batch)
from backend.tests.test_handover_api import create, get, production_app


DAY = date(2026, 11, 2)
MAX_SAFE_INTEGER = 2 ** 53 - 1


def row(**changes):
    return dict({"system": "ORDER", "region": "ROOM_A", "is_abnormal": False,
                 "job_remains": 8, "ignore_detail": "", "abnormal_detail": ""}, **changes)


def collect(monkeypatch, value):
    monkeypatch.setattr(site_adapters, "collect_batch", lambda *args: value)
    return collect_supplemental("production", DAY, "evening")["batch"]


def notice(batch):
    return notice_lines({"runtime_mode": "production", "supplemental": {"batch": batch}}, "evening")[0]


def test_batch_rows_keep_independent_states_and_verbatim_ignored_details(monkeypatch):
    ignored = "  EXAMPLE-IGNORE-001：忽略告警。\n保留原始换行和末尾空格。  "
    value = [row(system=" ORDER " + " " * 100, region=" ROOM_A ", ignore_detail=ignored),
             row(region="ROOM_B", job_remains=0, is_abnormal=True)]
    before = deepcopy(value)
    result = collect(monkeypatch, value)
    assert result["status"] == "ok" and result["source"] == "upstream"
    assert result["data"] == [row(ignore_detail=ignored), row(region="ROOM_B", job_remains=0, is_abnormal=True)]
    assert value == before
    assert "⏳ ORDER-ROOM_A：剩余批次：8" in notice(result)
    assert "✅ ORDER-ROOM_B：剩余批次：0｜❌ 有异常" in notice(result)
    assert ignored not in notice(result)
    assert "｜忽略：有" in notice(result) and "｜忽略：无" in notice(result)
    assert "失败批次" not in notice(result) and "完成率" not in notice(result)


@pytest.mark.parametrize("abnormal,remaining", [(False, 0), (False, 7), (True, 0), (True, 7)])
def test_completion_and_anomaly_are_independent_in_notice(monkeypatch, abnormal, remaining):
    result = collect(monkeypatch, [row(is_abnormal=abnormal, job_remains=remaining)])
    text = notice(result)
    assert ("｜❌ 有异常" in text) is abnormal
    assert "{} ORDER-ROOM_A：剩余批次：{}".format("✅" if remaining == 0 else "⏳", remaining) in text
    assert text.splitlines()[-1] == ("完整名单及原文见平台。" if abnormal else "忽略批次：无")


@pytest.mark.parametrize("value", [None, []])
def test_no_batch_rows_are_unknown_not_completed(monkeypatch, value):
    with pytest.raises(IntegrationNoData):
        validate_batch(value)
    result = collect(monkeypatch, value)
    assert result["status"] == "no_data" and result["data"] is None
    assert "待核实" in notice(result)
    assert "已完成" not in notice(result) and "剩余批次：0" not in notice(result)
    assert "忽略批次：无" not in notice(result)


@pytest.mark.parametrize("field", ["system", "region", "is_abnormal", "job_remains", "ignore_detail"])
def test_missing_batch_fields_do_not_default_to_normal(monkeypatch, field):
    value = row()
    del value[field]
    result = collect(monkeypatch, [value])
    assert result["status"] == "error" and result["data"] is None
    assert "获取失败" in notice(result)


def test_legacy_row_may_omit_abnormal_description(monkeypatch):
    legacy = row(is_abnormal=True)
    del legacy["abnormal_detail"]
    assert collect(monkeypatch, [legacy])["data"] == [row(is_abnormal=True)]


@pytest.mark.parametrize("fields", [
    {"system": ""}, {"system": "  "}, {"system": None}, {"system": 1}, {"system": "X" * 101},
    {"region": ""}, {"region": 1}, {"region": "X" * 101},
    {"is_abnormal": "false"}, {"is_abnormal": 0}, {"is_abnormal": None},
    {"job_remains": "0"}, {"job_remains": False}, {"job_remains": 1.0}, {"job_remains": -1},
    {"job_remains": MAX_SAFE_INTEGER + 1}, {"job_remains": None},
    {"ignore_detail": None}, {"ignore_detail": []}, {"ignore_detail": {}},
    {"abnormal_detail": None}, {"abnormal_detail": ["错误"]},
])
def test_invalid_batch_fields_do_not_become_counts_or_booleans(monkeypatch, fields):
    result = collect(monkeypatch, [row(**fields)])
    assert result["status"] == "error" and result["data"] is None


@pytest.mark.parametrize("value", ["", 0, False, {}, [None], [[]]])
def test_invalid_batch_containers_are_rejected(monkeypatch, value):
    result = collect(monkeypatch, value)
    assert result["status"] == "error" and result["data"] is None


def test_batch_identity_is_system_and_region_and_duplicates_are_rejected(monkeypatch):
    result = collect(monkeypatch, [row(), row(region="ROOM_B")])
    assert result["status"] == "ok" and len(result["data"]) == 2
    result = collect(monkeypatch, [row(), row(system=" ORDER ", region="ROOM_A ")])
    assert result["status"] == "error" and result["data"] is None


def test_batch_row_and_sum_limits_preserve_js_integer_accuracy(monkeypatch):
    values = [row(system="SYSTEM-{}".format(index), job_remains=0) for index in range(200)]
    assert collect(monkeypatch, values)["status"] == "ok"
    assert collect(monkeypatch, values + [row(system="extra")])["status"] == "error"
    assert collect(monkeypatch, [row(job_remains=MAX_SAFE_INTEGER)])["status"] == "ok"
    result = collect(monkeypatch, [row(job_remains=MAX_SAFE_INTEGER), row(region="ROOM_B", job_remains=1)])
    assert result["status"] == "error" and result["data"] is None


def test_ignored_text_is_not_parsed_counted_or_deducted(monkeypatch):
    ignored = " batch1\nbatch2, batch3\n" + "保留完整说明。" * 500
    result = collect(monkeypatch, [row(ignore_detail=ignored), row(region="ROOM_B", ignore_detail=" \n ")])
    assert result["data"][0]["ignore_detail"] == ignored
    assert result["data"][1]["ignore_detail"] == " \n "
    assert notice(result).count("剩余批次：8") == 2
    assert ignored not in notice(result)
    assert "忽略批次：无" not in notice(result)
    assert notice(result).count("｜忽略：有") == notice(result).count("｜忽略：无") == 1
    assert "忽略告警" not in notice(result)
    assert "剩余批次数已扣除忽略批次" not in notice(result)


def test_legacy_batch_summary_and_saved_snapshot_remain_unchanged(monkeypatch):
    legacy = {"summary": "旧记录的批次摘要", "details": ["旧记录完整说明"]}
    result = collect(monkeypatch, legacy)
    assert result["status"] == "ok" and result["data"] == legacy
    snapshot = {"runtime_mode": "production", "supplemental": {"batch": result}}
    before = deepcopy(snapshot)
    monkeypatch.setattr(site_adapters, "collect_batch", lambda *args: [row(job_remains=0)])
    returned = effective_supplemental(snapshot, "morning")
    assert returned["batch"]["data"] == legacy
    assert notice(returned["batch"]) == "【批次监控】\n旧记录的批次摘要\n旧记录完整说明"
    returned["batch"]["data"]["details"].append("不会写回历史")
    assert snapshot == before


def test_batch_snapshot_and_generated_notice_use_the_same_saved_rows(monkeypatch, tmp_path):
    ignored = "  已登记忽略：EXAMPLE-IGNORE-001\n现场原文  "
    values = [row(ignore_detail=ignored), row(region="ROOM_B", is_abnormal=True, job_remains=0,
                                              abnormal_detail="  任务失败\n上游返回 <error>  ")]
    monkeypatch.setattr(site_adapters, "collect_batch", lambda *args: values)
    settings = Settings(runtime_mode="production", database=tmp_path / "batch.sqlite3")
    with TestClient(production_app(settings)) as client:
        record = create(client, handover="evening", scenario="sample")
        assert record["snapshot"]["supplemental"]["batch"]["data"] == values
        assert notice(record["snapshot"]["supplemental"]["batch"]) in record["notice"]
        monkeypatch.setattr(site_adapters, "collect_batch", lambda *args: [row(job_remains=0)])
        assert get(client, record)["snapshot"]["supplemental"]["batch"]["data"] == values
    with TestClient(production_app(settings)) as client:
        saved = get(client, record)
        assert saved["snapshot"]["supplemental"]["batch"]["data"] == values
        assert saved["notice"] == record["notice"]


def test_batch_notice_matches_requested_compact_copy(monkeypatch):
    values = [row(system=system, region=region, job_remains=remaining)
              for system, region, remaining in [("ACT", "DB", 426), ("AUTH", "DB", 120),
                                                ("DASP", "DB", 122), ("DASP", "NFX", 81),
                                                ("DASP", "HF", 81)]]
    assert notice(collect(monkeypatch, values)) == (
        "【批次监控】\n"
        "⏳ ACT-DB：剩余批次：426｜无异常\n"
        "⏳ AUTH-DB：剩余批次：120｜无异常\n"
        "⏳ DASP-DB：剩余批次：122｜无异常\n"
        "⏳ DASP-NFX：剩余批次：81｜无异常\n"
        "⏳ DASP-HF：剩余批次：81｜无异常\n"
        "忽略批次：无"
    )


@pytest.mark.parametrize("description,expected,pending", [
    ("失败:a b 逾期未开始:c 逾期未结束:d", [("failed", ["a", "b"]), ("overdue_start", ["c"]), ("overdue_end", ["d"])], False),
    ("  逾期未结束 ： c\n失败：a\tb　失败 : a  逾期未开始: d  ",
     [("failed", ["a", "b"]), ("overdue_start", ["d"]), ("overdue_end", ["c"])], False),
    ("前置说明 失败:a b 未知类型:c d 逾期未开始:e", [("failed", ["a", "b"]), ("overdue_start", ["e"])], True),
    ("失败:a 失败:b a 逾期未开始:a", [("failed", ["a", "b"]), ("overdue_start", ["a"])], False),
    ("失败： 逾期未结束：", [("failed", []), ("overdue_end", [])], False),
    ("失败任务:job-1", [], True), ("任务调度异常，请核查日志", [], True), ("", [], False),
    ("\ufeff失败:a\u00a0逾期未结束:b\ufeff", [("failed", ["a"]), ("overdue_end", ["b"])], False),
])
def test_batch_abnormal_parser_matches_ui_categories_deduplication_and_unknown_headings(description, expected, pending):
    parsed = parse_batch_abnormal_detail(description)
    assert [(group["key"], group["batches"]) for group in parsed["groups"]] == expected
    assert [group["count"] for group in parsed["groups"]] == [len(names) for _, names in expected]
    assert parsed["hasUnparsed"] is pending


def test_batch_notice_keeps_category_counts_without_batch_names(monkeypatch):
    result = collect(monkeypatch, [row(is_abnormal=True, job_remains=0,
                                     abnormal_detail="失败:a b c d a 逾期未开始:start-a start-b 逾期未结束:end-a")])
    before = deepcopy(result)
    text = notice(result)
    assert "共 1 组｜异常 1 组｜未完成 0 组｜剩余批次 0" in text
    assert "已识别：失败 4｜逾期未开始 2｜逾期未结束 1" in text
    assert "✅ ORDER-ROOM_A：剩余批次：0｜❌ 有异常｜失败 4｜逾期未开始 2｜逾期未结束 1｜忽略：无" in text
    assert "失败名单预览" not in text and "a、b、c" not in text
    assert "start-a" not in text and "end-a" not in text
    assert text.endswith("完整名单及原文见平台。")
    assert result == before


@pytest.mark.parametrize("description", ["", "未知类型:a", "失败：", "失败:a 未知类型:b"])
def test_batch_notice_unknown_or_empty_category_is_pending_not_zero(monkeypatch, description):
    text = notice(collect(monkeypatch, [row(is_abnormal=True, abnormal_detail=description)]))
    main = next(line for line in text.splitlines() if line.startswith("⏳"))
    assert "描述待核实" in main and "描述待核实：1 组" in text
    assert "逾期未开始" not in text and "逾期未结束" not in text
    assert "无异常" not in text
    if description == "失败:a 未知类型:b":
        assert "失败 1" in main
    elif description == "失败：":
        assert "失败 待核实" in main
    else:
        assert "失败" not in text
    assert "未知类型" not in text


@pytest.mark.parametrize("description", ["失败:a", "未知标题:a", "失败："])
def test_batch_notice_flags_description_conflicting_with_normal_status(monkeypatch, description):
    text = notice(collect(monkeypatch, [row(is_abnormal=False, abnormal_detail=description)]))
    assert "异常 0 组" in text and "描述待核实：1 组" in text
    main = next(line for line in text.splitlines() if line.startswith("⏳"))
    assert "｜描述待核实｜状态与描述不一致" in main
    assert "无异常" not in main
    assert len(text.encode("utf-8")) <= 1800


def test_batch_notice_long_names_remain_in_platform_only(monkeypatch):
    names = [str(index) + "单" * 90 for index in range(4)]
    text = notice(collect(monkeypatch, [row(is_abnormal=True, abnormal_detail="失败:" + " ".join(names))]))
    assert "失败 4" in text
    for name in names:
        assert name[:47] not in text
    text = notice(collect(monkeypatch, [row(system="S{}".format(index), is_abnormal=True, abnormal_detail="失败:f{}".format(index))
                                       for index in range(4)]))
    assert "失败名单预览" not in text
    assert all("f{}".format(index) not in text for index in range(4))


@pytest.mark.parametrize("category", ["失败", "逾期未开始", "逾期未结束"])
def test_batch_notice_only_lists_present_categories_and_marks_normal_rooms(monkeypatch, category):
    text = notice(collect(monkeypatch, [row(is_abnormal=True, abnormal_detail=category + ":job-a job-b"),
                                       row(region="NORMAL", ignore_detail="已忽略任务"),
                                       row(region="DONE", job_remains=0)]))
    assert "已识别：{} 2".format(category) in text
    abnormal = next(line for line in text.splitlines() if "ORDER-ROOM_A" in line)
    assert "｜{} 2".format(category) in abnormal
    assert "无异常" not in abnormal
    for other in {"失败", "逾期未开始", "逾期未结束"} - {category}:
        assert other not in text
    for room in ("NORMAL", "DONE"):
        normal = next(line for line in text.splitlines() if "ORDER-" + room in line)
        assert "｜无异常" in normal and category not in normal
    assert "job-a" not in text and "job-b" not in text


def test_batch_notice_budget_keeps_global_totals_and_prioritizes_anomalies(monkeypatch):
    values = [row(system="正常{}".format(index), job_remains=0) for index in range(20)]
    values += [row(system="异常{}".format(index) + "很长系统名" * 15, region="很长机房名" * 20,
                   is_abnormal=True, job_remains=100,
                   abnormal_detail="失败:a a b 逾期未开始:c 逾期未结束:d", ignore_detail="忽略原文" * 5000)
               for index in range(8)]
    values.append(row(system="UNKNOWN", is_abnormal=True, job_remains=7, abnormal_detail="未识别标题:原文"))
    result = collect(monkeypatch, values)
    before = deepcopy(result)
    text = notice(result)
    assert len(text.encode("utf-8")) <= 1800
    assert "共 29 组｜异常 9 组｜未完成 9 组｜剩余批次 807" in text
    assert "已识别：失败 16｜逾期未开始 8｜逾期未结束 8" in text
    assert "描述待核实：1 组" in text
    main = [line for line in text.splitlines() if line.startswith(("⏳", "✅"))]
    assert 0 < len(main) <= 12 and all("有异常" in line for line in main)
    assert all("…" in line and "｜忽略：有" in line for line in main)
    assert "另有 {} 组未展开；完整名单及原文见平台。".format(29 - len(main)) in text
    assert "忽略原文" not in text and "正常0" not in text
    assert result == before
