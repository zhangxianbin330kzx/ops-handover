import pytest
import requests

from backend import site_adapters
from backend.app.config import Settings
from backend.app.integrations.messaging import WeComMessenger
from backend.tests.client import TestClient
from backend.tests.test_handover_api import check_remaining, PNG, action, get, production_app
from backend.tests.test_messaging import Session, gateway_response, success_body


def setup_gateway(tmp_path, response):
    settings = Settings(database=tmp_path / "gateway.sqlite3", runtime_mode="production",
                        robot_url="https://gateway.invalid/send", robot_group_id="123",
                        robot_response_verifier_configured=True)
    session = Session(response)
    sender = WeComMessenger(settings, session=session, verify_response=site_adapters.verify_robot_response)
    return settings, session, sender


@pytest.mark.parametrize("annotated", [False, True])
def test_gateway_success_persists_and_closure_is_a_separate_explicit_send(tmp_path, annotated):
    settings, session, sender = setup_gateway(tmp_path, gateway_response(success_body()))
    with TestClient(production_app(settings, messenger=sender)) as client:
        record = client.post("/api/handovers/current", json={"handover": "evening"}).json()
        ready = action(client, record, "/submit")
        brief = action(client, ready, "/deliveries/brief", {"image": PNG})
        assert brief["phase"] == "READY"
        pending = action(client, brief, "/deliveries/notice")
        assert pending["phase"] == "PENDING_CONFIRM"
        assert len(session.calls) == 2
        for kind in ("brief", "notice"):
            delivery = pending["deliveries"][kind]
            assert delivery["status"] == "success"
            assert delivery["receipt"]["gateway_response"] == {"http_status": 200, "retCode": "0000", "retMsg": "success"}
        initial_notice_task = pending["deliveries"]["notice"]["task_id"]
        checked = check_remaining(client, pending)
        if annotated:
            checked = action(client, checked, "/checks", {"item_id": checked["items"][0]["id"], "note": "测试批注：继续跟进"}, method="PATCH")
        confirmed = action(client, checked, "/confirm")
        title = "【OPS运维团队交接确认通知】"
        assert confirmed["notice"].startswith(title)
        assert confirmed["deliveries"]["notice"] is None
        assert len(session.calls) == 2  # 确认仅生成消息，等待用户确认推送。
        closed = action(client, confirmed, "/deliveries/notice")
        assert len(session.calls) == 3
        delivery = closed["deliveries"]["notice"]
        assert delivery["status"] == "success" and delivery["task_id"] != initial_notice_task
        sent = session.calls[-1][1]["json"]["reqData"]["ewechatMsg"]
        assert sent["content"] == confirmed["notice"]
        assert len(sent["content"].splitlines()) == 4
        assert sent["mentionedList"] == "" and sent["mentionedMobileList"] == []
        assert session.calls[1][1]["json"]["reqData"]["ewechatMsg"]["mentionedMobileList"] == ["test-phone"]
        assert "测试批注：继续跟进" not in sent["content"]

    with TestClient(production_app(settings, messenger=sender)) as restarted:
        restored = get(restarted, closed)
        assert restored["deliveries"]["notice"]["receipt"] == delivery["receipt"]
        repeated = action(restarted, restored, "/deliveries/notice")
        assert repeated["deliveries"]["notice"]["attempts"] == 1
        assert len(session.calls) == 3


@pytest.mark.parametrize("response", [gateway_response({"retCode": "UNCONFIRMED", "retMsg": "success"}), requests.Timeout("test-only timeout")])
def test_unknown_gateway_outcome_is_saved_and_cannot_be_resent(tmp_path, response):
    settings, session, sender = setup_gateway(tmp_path, response)
    with TestClient(production_app(settings, messenger=sender)) as client:
        record = client.post("/api/handovers/current", json={"handover": "morning"}).json()
        ready = action(client, record, "/submit")
        error = action(client, ready, "/deliveries/brief", {"image": PNG}, status=502)
        assert error["error"]["code"] == "DELIVERY_UNCERTAIN"
        saved = get(client, ready)
        assert saved["phase"] == "READY"
        assert saved["deliveries"]["brief"]["status"] == "unknown"
        assert saved["deliveries"]["brief"]["receipt"] is None
        error = action(client, saved, "/deliveries/brief", {"image": PNG}, status=409)
        assert error["error"]["code"] == "DELIVERY_UNCERTAIN"
        assert len(session.calls) == 1
