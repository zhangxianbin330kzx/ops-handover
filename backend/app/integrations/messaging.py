"""按用户提供的机器人网关截图封装请求；未配置时不发送、不伪造成功。"""
import base64
from datetime import datetime
import hashlib
import importlib
from uuid import uuid4

import requests

from backend import site_adapters
from .duty import CST
from ..errors import DeliveryRejected


def text_payload(group_id, text, mobiles):
    return {"groupId": group_id, "reqData": {"msgtype": "text", "ewechatMsg": {
        "content": text, "mentionedList": "", "mentionedMobileList": list(dict.fromkeys(mobiles)),
    }}}


def image_payload(group_id, png):
    return {"groupId": group_id, "fromChannel": "NEWMEDIA", "reqData": {
        "msgtype": "image", "ewechatMsg": {
            "base64": base64.b64encode(png).decode("ascii"),
            # 网关要求图片内容 MD5；Python 3.7 尚无 usedforsecurity 参数。
            "md5": hashlib.md5(png).hexdigest(),
        },
    }}


def response_evidence(response):
    """仅保存有限状态字段，不保存响应 data、请求正文或认证信息。"""
    evidence = {"http_status": response.status_code}
    try:
        body = response.json()
    except (ValueError, AttributeError):
        # 自定义 verifier 可以验证非 JSON 回执；补充证据不能推翻其判定。
        return evidence
    if isinstance(body, dict):
        for key, limit in (("retCode", 64), ("retMsg", 200)):
            value = body.get(key)
            if isinstance(value, str):
                value = value[:limit]
                try:
                    value.encode("utf-8")
                except UnicodeError:
                    continue
                evidence[key] = value
    return evidence


class SimulatedMessenger:
    mode = "simulated"
    group_id = "100000000000000001"

    def mode_for_group(self, group_id):
        return self.mode

    def send_text(self, text, *, task_id, recipients=(), failure_mode="success", group_id=None):
        if failure_mode == "notice-failed":
            raise DeliveryRejected("模拟文字推送失败，可重试同一任务")
        return self.receipt(task_id, group_id)

    def send_image(self, png, *, task_id, failure_mode="success", group_id=None):
        if failure_mode == "brief-failed":
            raise DeliveryRejected("模拟图片推送失败，可重试同一任务")
        return self.receipt(task_id, group_id)

    @staticmethod
    def receipt(task_id, group_id=None):
        return {"status": "simulated", "receipt_id": "local-" + uuid4().hex,
                "task_id": task_id, "group_id": group_id if group_id is not None else SimulatedMessenger.group_id,
                "at": datetime.now(CST).isoformat(timespec="seconds")}


class WeComMessenger:
    def __init__(self, settings, *, session=None, verify_response=None, verifier_configured=None):
        self.url, self.group_id = settings.robot_url, settings.robot_group_id
        self.session = session or requests.Session()
        self.verify_response = verify_response
        self.verifier_configured = bool(verify_response) if verifier_configured is None else verifier_configured

    @property
    def mode(self):
        return self.mode_for_group(self.group_id)

    def mode_for_group(self, group_id):
        return "wecom" if self.url and group_id and self.verify_response and self.verifier_configured else "wecom-unconfigured"

    def require_configured(self, group_id):
        if self.mode_for_group(group_id) != "wecom":
            raise DeliveryRejected("机器人地址、群 groupId 或响应判定方法未配置，未发送")

    def mobiles(self, recipients):
        result = []
        for person in recipients:
            mobile = person.get("mobilePhone")
            if not isinstance(mobile, str) or not mobile.strip():
                raise DeliveryRejected("所选通知对象缺少 mobilePhone，不能使用姓名或账号代替电话号码")
            result.append(mobile.strip())
        return list(dict.fromkeys(result))

    def send_text(self, text, *, task_id, recipients=(), failure_mode="success", group_id=None):
        target = self.group_id if group_id is None else group_id
        self.require_configured(target)
        return self.send(text_payload(target, text, self.mobiles(recipients)), task_id)

    def send_image(self, png, *, task_id, failure_mode="success", group_id=None):
        target = self.group_id if group_id is None else group_id
        self.require_configured(target)
        return self.send(image_payload(target, png), task_id)

    def send(self, payload, task_id):
        # 不附加未提供的网关幂等字段，不自动重试；超时/异常由服务层保存为结果未知。
        response = self.session.post(self.url, json=payload, headers={
            "Content-Type": "application/json", "Connection": "close",
        }, timeout=(5, 20), allow_redirects=False)
        # HTTP 200 不等于业务成功。verifier 根据真实响应契约返回 sent/rejected/unknown。
        try:
            outcome = self.verify_response(response)
        except Exception:
            raise RuntimeError("gateway response verification failed") from None
        if outcome == "rejected":
            raise DeliveryRejected("机器人网关明确拒绝发送，请检查配置后重试")
        if outcome != "sent" or not 200 <= response.status_code < 300:
            raise RuntimeError("gateway outcome unknown")
        return {"status": "sent", "receipt_id": "gateway-local-" + uuid4().hex,
                "task_id": task_id, "at": datetime.now(CST).isoformat(timespec="seconds"),
                "group_id": payload["groupId"],
                "evidence": "configured-response-verifier", "receipt_scope": "local",
                "gateway_response": response_evidence(response)}


def load_callable(path):
    if not path:
        return None
    try:
        module, name = path.rsplit(":", 1)
        callback = getattr(importlib.import_module(module), name)
        if not callable(callback):
            raise TypeError()
    except Exception:
        raise ValueError("适配入口必须指向有效的 模块名:函数名") from None
    return callback


def build_messenger(settings):
    if settings.runtime_mode == "demo":
        return SimulatedMessenger()
    if settings.robot_response_verifier:
        return WeComMessenger(settings, verify_response=load_callable(settings.robot_response_verifier), verifier_configured=True)
    return WeComMessenger(settings, verify_response=site_adapters.verify_robot_response,
                          verifier_configured=settings.robot_response_verifier_configured)
