"""Comprehensive tests for OPS Handover Platform V5.2 features (Phase 1 + 2 + 3)."""
import base64
from datetime import datetime, timedelta
from threading import Barrier, Thread
from uuid import uuid4

import pytest

from backend.app.integrations.duty import CST
from backend.app.integrations.sso_cache import SingleFlightTgcCache
from backend.tests.test_handover_api import client, create, settings  # noqa: F401


@pytest.fixture(autouse=True)
def _enable_demo_seed(monkeypatch):
    monkeypatch.setenv("OPS_SEED_DEMO", "1")


TINY_PNG_B64 = (
    "data:image/png;base64,"
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)


def test_issues_ledger_crud_sanitization_and_handover_filtering(client):
    # Demo seed populates all 5 categories; only 值班待办 defaults show_in_handover=True
    listing = client.get("/api/issues").json()
    assert listing["total"] >= 5
    assert listing["stats"]["handover_open_count"] >= 2
    assert listing["stats"]["wiki_rejected_count"] >= 1

    # Create a 值班待办 item (automatically shown in handover) with unsafe script stripped
    created = client.post("/api/issues", json={
        "reason_type": "值班待办",
        "system_code": "CORE",
        "urgency": "紧急",
        "assignee": "王五",
        "reporter": "张三",
        "title": "核心清算队列积压需跟进",
        "content_html": "<p>队列积压 <strong>1200</strong> 条</p><script>alert(1)</script>",
        "alert_no": "ALT-999",
        "wiki_url": "https://wiki.example.invalid/pages/viewpage.action?pageId=1",
    })
    assert created.status_code == 201
    issue = created.json()
    assert issue["show_in_handover"] is True
    assert "<script>" not in issue["content_html"]
    assert "<strong>1200</strong>" in issue["content_html"]

    # Create a 原因排查 item (NOT shown in handover by default)
    non_handover = client.post("/api/issues", json={
        "reason_type": "原因排查",
        "system_code": "DASP",
        "urgency": "中",
        "assignee": "赵六",
        "reporter": "李四",
        "title": "周例会跟踪项不进交接",
        "content_html": "<p>仅周例会排查</p>",
    }).json()
    assert non_handover["show_in_handover"] is False

    # Add worklog & convert JIRA
    logged = client.post(f"/api/issues/{issue['id']}/logs", json={
        "kind": "worklog", "author": "王五", "content": "已联系研发扩容消费者实例"
    }).json()
    assert logged["log_count"] >= 2

    jira = client.post(f"/api/issues/{issue['id']}/convert-jira", json={"actor": "王五"}).json()
    assert jira["jira_key"].startswith("CORE-")

    # Upload attachment via base64
    att = client.post("/api/issues/attachments", json={"filename": "shot.png", "data_url": TINY_PNG_B64})
    assert att.status_code == 201
    att_id = att.json()["id"]
    fetched = client.get(f"/api/issues/attachments/{att_id}")
    assert fetched.status_code == 200 and fetched.headers["Content-Type"].startswith("image/png")

    # Verify handover collection includes 值班待办 but excludes 原因排查
    handover = create(client, handover="morning", scenario="sample", day="2026-12-14")
    items = client.get(f"/api/handovers/{handover['id']}/items?revision={handover['revision']}&group=todos").json()
    titles = [item["raw"].get("title") or item["title"] for item in items["items"]]
    assert any("核心清算队列积压" in t for t in titles)
    assert not any("周例会跟踪项不进交接" in t for t in titles)


def test_dual_shift_changes_step_progress_and_correlation(client):
    # Morning shift ALSO collects changes in V5.2!
    morning = create(client, handover="morning", scenario="sample", day="2026-12-14")
    assert any(r["key"] == "changes" and r["status"] == "ok" for r in morning["snapshot"]["requests"])
    assert morning["change_board"]["total"] > 0
    assert morning["change_board"]["buckets"]["in_progress"] + morning["change_board"]["buckets"]["risk_blocked"] >= 1

    # Update manual step progress for an unstarted change and verify persistence across handovers
    upd = client.put("/api/changes/EXAMPLE-CHANGE-004/progress", json={
        "stage": "verifying",
        "current_step_note": "灰度阈值已生效，正在核对告警收敛",
        "next_shift_action": "请白班 10:00 确认无误报后收口",
        "rollback_ready": True,
        "updated_by": "张三",
    })
    assert upd.status_code == 200

    # Evening shift inherits the exact same order progress!
    evening = create(client, handover="evening", scenario="sample", day="2026-12-14")
    items = client.get(
        f"/api/handovers/{evening['id']}/items?revision={evening['revision']}&group=changes"
    ).json()
    target = next(i for i in items["items"] if i["raw"]["orderId"] == "EXAMPLE-CHANGE-004")
    assert target["raw"]["progress_stage"] == "verifying"
    assert "灰度阈值已生效" in target["raw"]["current_step_summary"]
    assert target["raw"]["next_shift_action"] == "请白班 10:00 确认无误报后收口"
    assert target["raw"]["rollback_ready"] is True


def test_operational_controls_silences_only(client):
    data = client.get("/api/controls").json()
    assert data["summary"]["active_silences"] >= 1
    assert data["summary"]["overdue_silences"] >= 1
    assert "active_workarounds" not in data["summary"]
    assert all(item["kind"] == "silence" for item in data["items"])

    # Temporary workaround kind has been removed and must be rejected
    rejected = client.post("/api/controls", json={
        "kind": "workaround",
        "system_code": "PAY",
        "target": "pay-gateway",
        "category": "熔断降级",
        "summary": "已下线的临时处置",
        "operator": "张三",
    })
    assert rejected.status_code == 422

    created = client.post("/api/controls", json={
        "kind": "silence",
        "system_code": "PAY",
        "target": "pay-gateway-timeout",
        "category": "发布静默",
        "summary": "PAY 发布窗口静默常规超时告警",
        "operator": "张三",
        "expected_restore_at": (datetime.now(CST) + timedelta(hours=2)).strftime("%Y-%m-%d %H:%M:%S"),
    }).json()
    assert created["status"] == "active"
    assert created["kind"] == "silence"

    restored = client.post(f"/api/controls/{created['id']}/restore", json={
        "restored_by": "王五", "restore_note": "发布完成，已恢复告警"
    }).json()
    assert restored["status"] == "restored"


def test_nine_core_systems_change_release_atomic_stats_and_ai_summary(client, monkeypatch):
    rec = create(client, handover="evening", scenario="sample", day="2026-12-14")
    board = rec["change_board"]
    expected_systems = ["PAY", "ACT", "AUTH", "DASP", "DPS", "LMP", "CIMS", "BPC", "DSI"]
    assert board["core_system_order"] == expected_systems
    assert [row["system"] for row in board["core_systems"]] == expected_systems

    by_sys = {row["system"]: row for row in board["core_systems"]}
    # PAY in updated fixture has 3 orders: 1 change + 2 releases (1 completed, 1 in_progress, 1 not_started)
    pay = by_sys["PAY"]
    assert pay["total_orders"] == 3
    assert pay["change_count"] == 1
    assert pay["release_count"] == 2
    assert pay["completed_count"] == 1
    assert pay["in_progress_count"] == 1
    assert pay["not_started_count"] == 1
    assert pay["unfinished_count"] == 2
    assert pay["auto_count"] == 3
    assert pay["manual_count"] == 0
    assert pay["atom_total"] == 11
    assert pay["atom_done"] == 5
    assert pay["atom_running"] == 1
    assert pay["atom_pending"] == 5

    # AUTH has 1 manual in-progress change with 4 atoms (2 done, 1 running, 1 pending)
    auth = by_sys["AUTH"]
    assert auth["total_orders"] == 1
    assert auth["change_count"] == 1
    assert auth["manual_count"] == 1
    assert auth["atom_total"] == 4
    assert auth["atom_done"] == 2
    assert auth["atom_running"] == 1
    assert auth["atom_pending"] == 1

    # Totals aggregate across all 12 orders
    totals = board["totals"]
    assert totals["total_orders"] == 12
    assert totals["change_count"] == 8
    assert totals["release_count"] == 4
    assert totals["auto_count"] == 9
    assert totals["manual_count"] == 3
    assert totals["completed_count"] + totals["unfinished_count"] == 12
    assert totals["atom_total"] == sum(s["atom_total"] for s in board["core_systems"])
    assert totals["atom_done"] == sum(s["atom_done"] for s in board["core_systems"])
    assert totals["atom_pending"] == sum(s["atom_pending"] for s in board["core_systems"])

    # Filtering by core_system & order_category works cleanly
    pay_items = client.get(
        f"/api/handovers/{rec['id']}/items?revision={rec['revision']}&group=changes&core_system=PAY"
    ).json()
    assert pay_items["total"] == 3
    assert all(item["raw"]["core_system"] == "PAY" for item in pay_items["items"])

    rel_items = client.get(
        f"/api/handovers/{rec['id']}/items?revision={rec['revision']}&group=changes&order_category=release"
    ).json()
    assert rel_items["total"] == totals["release_count"]
    assert all(item["raw"]["order_category"] == "release" for item in rel_items["items"])

    # Notice text includes 9-system summary & has no 临时处置 wording
    assert "临时处置" not in rec["notice"]
    assert "PAY（" in rec["notice"]
    assert "原子执行" in rec["notice"]

    # AI Change Summary falls back cleanly to rule engine when AI is unconfigured
    rule_res = client.post(f"/api/handovers/{rec['id']}/changes/ai-summary")
    assert rule_res.status_code == 200
    rule_body = rule_res.json()
    assert rule_body["mode"] == "rule"
    assert "PAY" in rule_body["summary"]
    assert "原子" in rule_body["summary"]
    assert "变更" in rule_body["summary"] and "发布" in rule_body["summary"]

    # AI Change Summary uses configured LLM when enabled (mocked network call, never leaks API key)
    ai_cfg = client.get("/api/settings/ai").json()
    secret = "sk-change-summary-secret-4321"
    client.put("/api/settings/ai", json={
        "enabled": True,
        "url": "https://api.deepseek.com",
        "model": "deepseek-chat",
        "api_key": secret,
        "expected_version": ai_cfg["version"],
    })

    captured = {}

    class DummyResp:
        status_code = 200

        def json(self):
            return {"choices": [{"message": {"content": "【AI汇总】PAY 共 3 单（2变更1发布），已完成1单，原子已完成6/12，待执行5个。"}}]}

    def fake_post(url, headers=None, json=None, timeout=None, allow_redirects=False):
        captured["url"] = url
        captured["model"] = (json or {}).get("model")
        return DummyResp()

    monkeypatch.setattr("backend.app.copilot.requests.post", fake_post)
    ai_res = client.post(f"/api/handovers/{rec['id']}/changes/ai-summary")
    assert ai_res.status_code == 200
    assert secret not in ai_res.text
    ai_body = ai_res.json()
    assert ai_body["mode"] == "ai"
    assert ai_body["model"] == "deepseek-chat"
    assert captured["url"] == "https://api.deepseek.com/v1/chat/completions"
    assert "PAY 共 3 单" in ai_body["summary"]

    # High-impact detection: Head Office / NUCC / UnionPay + DB/Big-Table DDL + High-Privilege
    assert totals["head_office_count"] == 3  # PAY-008, DASP-006, ACT-010
    assert totals["nucc_count"] == 2         # PAY-008, PAY-011
    assert totals["unionpay_count"] == 2     # PAY-003, PAY-011
    assert totals["key_org_count"] == 5      # 003, 006, 008, 010, 011
    assert totals["big_table_ddl_count"] == 3  # LMP-002, DASP-006, ACT-010
    assert totals["db_ddl_count"] >= 3
    assert totals["high_privilege_count"] == 3  # LMP-002, AUTH-009, ACT-010

    # Impact filtering endpoints work accurately
    hq_items = client.get(
        f"/api/handovers/{rec['id']}/items?revision={rec['revision']}&group=changes&impact_filter=head_office"
    ).json()
    assert hq_items["total"] == 3
    assert all(item["raw"]["involves_head_office"] is True for item in hq_items["items"])

    nucc_items = client.get(
        f"/api/handovers/{rec['id']}/items?revision={rec['revision']}&group=changes&impact_filter=nucc"
    ).json()
    assert nucc_items["total"] == 2
    assert all(item["raw"]["involves_nucc"] is True for item in nucc_items["items"])

    cup_items = client.get(
        f"/api/handovers/{rec['id']}/items?revision={rec['revision']}&group=changes&impact_filter=unionpay"
    ).json()
    assert cup_items["total"] == 2
    assert all(item["raw"]["involves_unionpay"] is True for item in cup_items["items"])

    ddl_items = client.get(
        f"/api/handovers/{rec['id']}/items?revision={rec['revision']}&group=changes&impact_filter=big_table_ddl"
    ).json()
    assert ddl_items["total"] == 3
    assert all(item["raw"]["is_big_table_ddl"] is True for item in ddl_items["items"])

    hp_items = client.get(
        f"/api/handovers/{rec['id']}/items?revision={rec['revision']}&group=changes&impact_filter=high_privilege"
    ).json()
    assert hp_items["total"] == 3
    assert all(item["raw"]["involves_high_privilege"] is True for item in hp_items["items"])

    # Notice & rule summary both call out Head Office / NUCC / UnionPay / DDL / High-Privilege
    assert "重点高敏识别：" in rec["notice"]
    assert "总行" in rule_body["summary"] and "网联" in rule_body["summary"] and "银联" in rule_body["summary"]
    assert "大表DDL" in rule_body["summary"] and "高权" in rule_body["summary"]

    # Manual impact tagging persists across shifts via PUT /api/changes/<id>/progress
    upd = client.put("/api/changes/EXAMPLE-CHANGE-001/progress", json={
        "stage": "preparing",
        "updated_by": "张三",
        "impacts": {
            "involves_head_office": True,
            "involves_nucc": False,
            "involves_unionpay": True,
            "involves_db_ddl": True,
            "is_big_table_ddl": True,
            "involves_high_privilege": True,
            "privilege_order_id": "EXAMPLE-DB-0099",
            "ddl_detail": "t_cims_inv (5千万行) 加索引",
        },
    })
    assert upd.status_code == 200
    reloaded = client.get(f"/api/handovers/{rec['id']}").json()
    assert reloaded["change_board"]["totals"]["head_office_count"] == 4
    assert reloaded["change_board"]["totals"]["big_table_ddl_count"] == 4
    assert reloaded["change_board"]["totals"]["high_privilege_count"] == 4


def test_single_module_recollect_and_reason_carryover(client):
    rec = create(client, handover="evening", scenario="sample", day="2026-12-14")
    assert rec["exception_items"]
    reasons = {item["id"]: f"已完成详细日志核查，确认 {item['title']} 属于已知批量波动" for item in rec["exception_items"]}
    saved = client.patch(f"/api/handovers/{rec['id']}", json={
        "expected_version": rec["version"], "exception_reasons": reasons
    }).json()
    assert all(item["reason"] for item in saved["exception_items"])

    # Single-module retry for batch preserves all filled reasons via business key carry-over
    retried = client.post(f"/api/handovers/{saved['id']}/recollect-module", json={
        "expected_version": saved["version"], "module": "batch"
    })
    assert retried.status_code == 200
    body = retried.json()
    assert len(body["inherited_reason_ids"]) == len(saved["exception_items"])
    assert all(item["reason"] for item in body["exception_items"])


def test_reject_workflow_and_manual_delivery_resolve(client):
    rec = create(client, handover="morning", scenario="sample", day="2026-12-14")
    reasons = {item["id"]: "已完成详细排查并记录根因说明，可交接" for item in rec["exception_items"]}
    rec = client.patch(f"/api/handovers/{rec['id']}", json={
        "expected_version": rec["version"], "exception_reasons": reasons
    }).json()
    rec = client.post(f"/api/handovers/{rec['id']}/submit", json={"expected_version": rec["version"]}).json()
    rec = client.post(f"/api/handovers/{rec['id']}/deliveries/brief", json={
        "expected_version": rec["version"], "image": TINY_PNG_B64
    }).json()
    rec = client.post(f"/api/handovers/{rec['id']}/deliveries/notice", json={
        "expected_version": rec["version"]
    }).json()
    assert rec["phase"] == "PENDING_CONFIRM"

    # Incoming shift rejects handover cleanly
    rejected = client.post(f"/api/handovers/{rec['id']}/reject", json={
        "expected_version": rec["version"],
        "category": "变更进度不明确",
        "reason": "请补充 EXAMPLE-CHANGE-008 灰度切流当前进度后再交班",
    })
    assert rejected.status_code == 200
    rej_body = rejected.json()
    assert rej_body["phase"] == "REJECTED"
    assert "退回通知" in rej_body["notice"]


def test_copilot_diff_briefing_similar_history_and_draft_reason(client):
    first = create(client, handover="morning", scenario="sample", day="2026-12-13")
    reasons = {item["id"]: "报表系统历史定时任务内存抖动，已扩容至 8G 恢复" for item in first["exception_items"]}
    client.patch(f"/api/handovers/{first['id']}", json={
        "expected_version": first["version"], "exception_reasons": reasons
    })

    second = create(client, handover="evening", scenario="sample", day="2026-12-14")
    diff = client.get(f"/api/handovers/{second['id']}/diff").json()
    assert diff["has_previous"] is True

    briefing = client.get(f"/api/handovers/{second['id']}/briefing").json()
    assert briefing["markdown"] and briefing["plain_text"]

    first_ex = second["exception_items"][0]
    draft = client.post(f"/api/handovers/{second['id']}/assistant/draft-reason", json={
        "item_id": first_ex["id"]
    }).json()
    assert draft["draft"] and len(draft["draft"]) > 20

    sim = client.get(f"/api/handovers/{second['id']}/similar-history?system=报表系统&q=报表").json()
    assert len(sim["items"]) >= 1


def test_analytics_audit_export_and_diagnostics_self_check(client):
    create(client, handover="evening", scenario="sample", day="2026-12-14")
    summary = client.get("/api/analytics/summary?days=30").json()
    assert summary["kpi"]["total_handovers"] >= 1
    assert summary["kpi"]["issues_total"] >= 5

    audit = client.get("/api/analytics/audit-export?days=30").json()
    assert audit["export_version"] == "ops-handover-audit-v5.2"
    assert len(audit["audit_trail"]) >= 1

    check = client.post("/api/diagnostics/self-check").json()
    assert check["database"]["status"] == "ok"
    assert len(check["adapters"]) >= 10


def test_single_flight_tgc_cache_coalesces_concurrent_logins():
    cache = SingleFlightTgcCache(ttl_seconds=60)
    calls = []
    barrier = Barrier(3)

    def fetch():
        calls.append(1)
        return f"TGC-{len(calls)}"

    results = []

    def worker():
        barrier.wait()
        results.append(cache.get(fetch))

    threads = [Thread(target=worker) for _ in range(3)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert len(calls) == 1
    assert results == ["TGC-1", "TGC-1", "TGC-1"]
    cache.invalidate("TGC-1")
    assert cache.get(fetch) == "TGC-2"
    assert len(calls) == 2


def test_ai_settings_frontend_configuration_hides_api_keys(client):
    initial = client.get("/api/settings/ai")
    assert initial.status_code == 200
    body = initial.json()
    assert "api_key" not in body
    assert body["api_key_configured"] is False
    assert body["configured"] is False

    secret = "sk-super-secret-production-token-9876"
    saved = client.put("/api/settings/ai", json={
        "enabled": True,
        "url": "https://api.deepseek.com",
        "model": "deepseek-chat",
        "api_key": secret,
        "max_tokens": 8192,
        "stream": True,
        "enable_thinking": False,
        "thinking_style": "omit",
        "response_format": "json_object",
        "expected_version": body["version"],
    })
    assert saved.status_code == 200
    saved_body = saved.json()
    assert secret not in saved.text
    assert "api_key" not in saved_body
    assert saved_body["resolved_url"] == "https://api.deepseek.com/v1/chat/completions"
    assert saved_body["api_key_configured"] is True
    assert saved_body["api_key_masked"] == "••••9876"
    assert saved_body["configured"] is True
    assert saved_body["source"] == "saved"

    # Assistant status activates immediately without restart
    assert client.get("/api/assistant/status").json()["configured"] is True

    # Updating other fields with blank api_key preserves the hidden key
    updated = client.put("/api/settings/ai", json={
        "enabled": True,
        "url": "https://llm.internal.example/v1/chat/completions",
        "model": "DeepSeek-R1-OPS",
        "api_key": "",
        "max_tokens": 16384,
        "stream": True,
        "enable_thinking": True,
        "thinking_style": "chat_template_kwargs",
        "response_format": "prompt",
        "expected_version": saved_body["version"],
    })
    assert updated.status_code == 200
    upd_body = updated.json()
    assert secret not in updated.text
    assert upd_body["model"] == "DeepSeek-R1-OPS"
    assert upd_body["api_key_configured"] is True
    assert upd_body["api_key_masked"] == "••••9876"

    # Audit trail never stores raw API key
    audit = client.get("/api/analytics/audit-export?days=7")
    assert secret not in audit.text

    # Explicit clear_api_key wipes saved key
    cleared = client.put("/api/settings/ai", json={
        "enabled": False,
        "url": "https://llm.internal.example/v1/chat/completions",
        "model": "DeepSeek-R1-OPS",
        "clear_api_key": True,
        "max_tokens": 16384,
        "stream": True,
        "enable_thinking": True,
        "thinking_style": "chat_template_kwargs",
        "response_format": "prompt",
        "expected_version": upd_body["version"],
    })
    assert cleared.status_code == 200
    assert cleared.json()["api_key_configured"] is False
    assert cleared.json()["api_key_masked"] == ""
    assert client.get("/api/assistant/status").json()["configured"] is False
