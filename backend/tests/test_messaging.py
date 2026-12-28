import base64
import hashlib
import json
from types import SimpleNamespace

import pytest
import requests

from backend import site_adapters
from backend.app import domain
from backend.app.config import PROJECT, Settings
from backend.app.errors import DeliveryRejected
from backend.app.integrations.messaging import WeComMessenger, image_payload, text_payload


class Session:
    def __init__(self, response=None):
        self.calls = []
        self.response = response if response is not None else SimpleNamespace(status_code=200)

    def post(self, url, **kwargs):
        self.calls.append((url, kwargs))
        if isinstance(self.response, Exception):
            raise self.response
        return self.response


def messenger(response=None, **kwargs):
    return WeComMessenger(Settings(robot_url="https://gateway.invalid/send", robot_group_id="100000000000000019"),
                          session=Session(response), **kwargs)


def gateway_response(body, status=200):
    response = requests.Response()
    response.status_code = status
    response._content = json.dumps(body).encode("utf-8")
    response.headers["Content-Type"] = "application/json"
    return response


def success_body():
    return json.loads((PROJECT / "docs/examples/robot-send-success.json").read_text(encoding="utf-8"))


def test_image_contract_preserves_exact_bytes_and_uses_gateway_field_names():
    png = b"PNG test bytes\x00\xff"
    payload = image_payload("100000000000000019", png)
    assert payload == {"groupId": "100000000000000019", "fromChannel": "NEWMEDIA", "reqData": {
        "msgtype": "image", "ewechatMsg": {"base64": base64.b64encode(png).decode(),
        "md5": hashlib.md5(png).hexdigest()}}}


def test_text_contract_mentions_phone_numbers_and_deduplicates():
    assert text_payload("100000000000000019", "正文", ["phone-a", "phone-a", "phone-b"]) == {
        "groupId": "100000000000000019", "reqData": {"msgtype": "text", "ewechatMsg": {
            "content": "正文", "mentionedList": "", "mentionedMobileList": ["phone-a", "phone-b"]}}}


def test_missing_response_contract_never_sends_even_with_url_and_group():
    sender = messenger()
    with pytest.raises(DeliveryRejected, match="响应判定"):
        sender.send_image(b"image", task_id="task")
    assert sender.session.calls == []


def test_mobiles_use_selected_duty_phone_directly_and_deduplicate():
    sender = messenger(verify_response=lambda response: "sent")
    sender.send_text("正文", task_id="task", recipients=[
        {"userAccount": "one", "mobilePhone": " phone-a "},
        {"userAccount": "two", "mobilePhone": "phone-b"},
        {"userAccount": "one", "mobilePhone": "phone-a"}])
    url, request = sender.session.calls[0]
    assert request["json"]["reqData"]["ewechatMsg"]["mentionedMobileList"] == ["phone-a", "phone-b"]
    assert request["timeout"] == (5, 20) and request["allow_redirects"] is False
    assert "task_id" not in request["json"]


@pytest.mark.parametrize("mobile", [None, "", "  ", 123])
def test_missing_or_invalid_duty_phone_blocks_before_post(mobile):
    sender = messenger(verify_response=lambda response: "sent")
    with pytest.raises(DeliveryRejected, match="mobilePhone"):
        sender.send_text("正文", task_id="task", recipients=[{"userAccount": "account", "mobilePhone": mobile}])
    assert sender.session.calls == []


def test_http_200_without_verified_business_success_stays_unknown_and_is_not_retried():
    sender = messenger(verify_response=lambda response: "unknown")
    with pytest.raises(RuntimeError):
        sender.send_image(b"image", task_id="task")
    assert len(sender.session.calls) == 1


def test_explicit_gateway_rejection_is_retryable_and_verified_success_has_local_receipt():
    sender = messenger(verify_response=lambda response: "rejected")
    with pytest.raises(DeliveryRejected):
        sender.send_image(b"image", task_id="task")
    sender.verify_response = lambda response: "sent"
    receipt = sender.send_image(b"image", task_id="task")
    assert receipt["status"] == "sent" and receipt["receipt_scope"] == "local"


@pytest.mark.parametrize("kind", ["image", "text"])
def test_screenshot_success_response_is_verified_for_both_message_types(kind):
    body = success_body()
    assert body == {"data": None, "retCode": "0000", "retMsg": "success"}
    sender = messenger(gateway_response(body), verify_response=site_adapters.verify_robot_response)
    if kind == "image":
        receipt = sender.send_image(b"image", task_id="image-task")
    else:
        receipt = sender.send_text("测试正文", task_id="text-task", recipients=[{"mobilePhone": "test-phone"}])
    assert receipt["status"] == "sent"
    assert receipt["gateway_response"] == {"http_status": 200, "retCode": "0000", "retMsg": "success"}
    assert receipt["receipt_scope"] == "local"
    assert len(sender.session.calls) == 1


@pytest.mark.parametrize("body", [None, [], True, "success", {"retMsg": "success"},
    {"retCode": None}, {"retCode": 0}, {"retCode": False}, {"retCode": "0"},
    {"retCode": "0001"}, {"retCode": " 0000"}, {"retCode": "0000 "}])
def test_unconfirmed_return_codes_or_shapes_remain_unknown(body):
    assert site_adapters.verify_robot_response(gateway_response(body)) == "unknown"


@pytest.mark.parametrize("status", [199, 301, 400, 500])
def test_success_body_does_not_override_non_success_http_status(status):
    sender = messenger(gateway_response(success_body(), status), verify_response=site_adapters.verify_robot_response)
    with pytest.raises(RuntimeError, match="outcome unknown"):
        sender.send_image(b"image", task_id="task")
    assert len(sender.session.calls) == 1


@pytest.mark.parametrize("content", [b"", b"<html>success</html>", b'{"retCode":'])
def test_invalid_json_is_unknown(content):
    response = gateway_response(None)
    response._content = content
    assert site_adapters.verify_robot_response(response) == "unknown"


def test_retmsg_is_explanatory_and_only_the_observed_string_code_confirms_success():
    assert site_adapters.verify_robot_response(gateway_response({"retCode": "0000", "retMsg": "处理成功"})) == "sent"
    assert site_adapters.verify_robot_response(gateway_response({"retCode": "unconfirmed", "retMsg": "success"})) == "unknown"


def test_success_evidence_is_limited_to_status_fields_and_bounded_strings():
    response = gateway_response({"retCode": "0000", "retMsg": "x" * 500, "data": {"private": "do not persist"}, "extra": "ignored"})
    sender = messenger(response, verify_response=site_adapters.verify_robot_response)
    receipt = sender.send_image(b"image", task_id="task")
    assert receipt["gateway_response"] == {"http_status": 200, "retCode": "0000", "retMsg": "x" * 200}
    assert "do not persist" not in json.dumps(receipt)


def test_non_json_custom_verifier_success_is_preserved_when_supplementary_evidence_is_unavailable():
    response = gateway_response(None)
    response._content = b"custom gateway accepted"
    sender = messenger(response, verify_response=lambda response: "sent")
    receipt = sender.send_image(b"image", task_id="task")
    assert receipt["status"] == "sent"
    assert receipt["gateway_response"] == {"http_status": 200}


def test_invalid_unicode_in_optional_gateway_message_does_not_block_receipt_storage():
    sender = messenger(gateway_response({"retCode": "0000", "retMsg": "\ud800"}), verify_response=site_adapters.verify_robot_response)
    receipt = sender.send_image(b"image", task_id="task")
    assert receipt["gateway_response"] == {"http_status": 200, "retCode": "0000"}
    json.dumps(receipt, ensure_ascii=False).encode("utf-8")


def test_timeout_is_not_automatically_retried():
    sender = messenger(requests.Timeout("test timeout"), verify_response=site_adapters.verify_robot_response)
    with pytest.raises(requests.Timeout):
        sender.send_image(b"image", task_id="task")
    assert len(sender.session.calls) == 1


@pytest.mark.parametrize("phase,role", [("DRAFT", "incoming"), ("READY", "incoming"),
                                       ("REJECTED", "outgoing"), ("CONFIRMED", None), ("CONFIRMED_WITH_NOTE", None)])
def test_notification_recipient_follows_stage_and_selected_shift(phase, role):
    people = {key: {"teamName": "A岗", "userName": key, "userAccount": key,
                    "mobilePhone": "phone-" + key} for key in ("outgoing", "incoming")}
    record = {"phase": phase, "picks": {}, "snapshot": {"duty": {
        key: {"members": [person], "person": person, "duty_date": "2026-10-29",
              "shift": "day_shift"} for key, person in people.items()}}}
    assert domain.notification_recipients(record) == ([people[role]] if role else [])
