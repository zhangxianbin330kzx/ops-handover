"""适配排班查询；接口地址与岗位名称由配置提供，SSO 凭据由登录模块提供。"""
from datetime import date, datetime, timedelta, timezone
import importlib
import json

import requests

from backend import site_adapters, site_config
from ..errors import IntegrationNoData, IntegrationNotConfigured, IntegrationUnavailable
from .sso_cache import GLOBAL_TGC_CACHE

CST = timezone(timedelta(hours=8))
A_POST = site_config.DUTY_A_POST
DISPATCH_POST = site_config.DUTY_DISPATCH_POST
PLANS = {
    "morning": {"outgoing": (-1, "night_shift"), "incoming": (0, "day_shift")},
    "evening": {"outgoing": (0, "day_shift"), "incoming": (0, "night_shift")},
}


def member_key(person):
    return (person.get("teamName") or "") + "|" + (person.get("userAccount") or person.get("userName") or "")


def handover_side(members, shift, duty_date):
    dispatch = [row for row in members if row.get("teamName") == DISPATCH_POST]
    candidates = dispatch or [row for row in members if row.get("teamName") == A_POST]
    post = "调度" if dispatch else "A 岗"
    note = (f"{post}有 {len(candidates)} 人，需指定" if candidates else
            "未匹配交接岗位，请指定" if members else "本班未排人员")
    return {"duty_date": duty_date.isoformat(), "shift": shift, "members": members,
            "person": candidates[0] if len(candidates) == 1 else None,
            "note": "" if len(candidates) == 1 else note}


def handover_duty(provider, handover, handover_date, scenario="sample"):
    rosters = {}
    result = {"handover": handover, "handover_date": handover_date.isoformat()}
    for role, (offset, shift) in PLANS[handover].items():
        day = handover_date + timedelta(days=offset)
        if day not in rosters:
            rosters[day] = validate_roster(provider.roster(day, handover_date, scenario))
        result[role] = handover_side(rosters[day][shift], shift, day)
    return result


def validate_roster(payload):
    if payload is None:
        raise IntegrationNoData("排班接口未返回查询结果")
    if not isinstance(payload, dict) or not all(
        isinstance(payload.get(key), list) and all(isinstance(row, dict) for row in payload[key])
        for key in ("day_shift", "night_shift")
    ):
        raise IntegrationUnavailable("排班返回结构无效")
    if any(row.get(field) is not None and not isinstance(row[field], str)
           for shift in ("day_shift", "night_shift") for row in payload[shift]
           for field in ("teamName", "userName", "userAccount", "mobilePhone")):
        raise IntegrationUnavailable("排班人员字段必须为字符串或空值")
    return payload


class SampleDutyProvider:
    source = "sample"

    def __init__(self, data_dir):
        self.data_dir = data_dir

    def roster(self, day, handover_date, scenario):
        if scenario == "failed":
            raise IntegrationUnavailable("值班人员模拟接口暂不可用")
        if scenario == "empty":
            return {"day_shift": [], "night_shift": []}
        name = "当天值班接口返回示例.json" if day == handover_date else "前一天值班接口返回示例.json"
        try:
            return validate_roster(json.loads((self.data_dir / name).read_text(encoding="utf-8")))
        except (OSError, ValueError) as error:
            raise IntegrationUnavailable("值班样例无法读取或 JSON 无效") from error


class ScheduleDutyProvider:
    source = "upstream"

    def __init__(self, get_tgc, session=None, *, url=None, use_tgc_cache=True):
        self.get_tgc = get_tgc
        self.session = session or requests.Session()
        self.url = site_config.DUTY_URL if url is None else url
        self.use_tgc_cache = use_tgc_cache

    def _obtain_token(self, force_refresh=False):
        if self.use_tgc_cache and self.get_tgc is site_adapters.get_tgc:
            return GLOBAL_TGC_CACHE.get(self.get_tgc, force_refresh=force_refresh)
        return self.get_tgc()

    def roster(self, day, handover_date=None, scenario="sample"):
        # 查询约定：北京时间当天中午、毫秒时间戳、TGC Cookie。
        timestamp = int(datetime(day.year, day.month, day.day, 12, tzinfo=CST).timestamp() * 1000)
        try:
            if not isinstance(self.url, str) or not self.url.strip():
                raise IntegrationNotConfigured("排班查询地址未配置")
            token = self._obtain_token(force_refresh=False)
            if not isinstance(token, str) or not token.strip():
                raise IntegrationNotConfigured("SSO 登录没有返回有效 TGC，未查询排班")
            response = self.session.get(self.url, params={"dutyDate": timestamp},
                                        headers={"Content-Type": "application/json;charset=UTF-8"},
                                        cookies={"TGC": token}, timeout=10)
            if response.status_code in (401, 403, 302) and self.use_tgc_cache and self.get_tgc is site_adapters.get_tgc:
                GLOBAL_TGC_CACHE.invalidate(token)
                token = self._obtain_token(force_refresh=True)
                response = self.session.get(self.url, params={"dutyDate": timestamp},
                                            headers={"Content-Type": "application/json;charset=UTF-8"},
                                            cookies={"TGC": token}, timeout=10)
            response.raise_for_status()
            data = response.json().get("data")
        except IntegrationUnavailable:
            raise
        except Exception as error:
            # 不把 Cookie、登录响应或第三方异常正文送到前端/日志。
            raise IntegrationUnavailable("正式排班查询失败，请检查内网连接与 SSO 登录") from error
        if data is None:
            raise IntegrationNoData("正式排班未返回查询结果")
        if not isinstance(data, dict) or not all(isinstance(data.get(key), list) for key in ("m", "n")):
            raise IntegrationUnavailable("正式排班未返回有效的白班/晚班列表")
        result = {}
        for key, shift in (("m", "day_shift"), ("n", "night_shift")):
            members = []
            for team in data[key]:
                if not isinstance(team, dict) or not isinstance(team.get("teamSchedule"), list):
                    raise IntegrationUnavailable("正式排班 teamSchedule 结构无效")
                for person in team["teamSchedule"]:
                    if not isinstance(person, dict):
                        raise IntegrationUnavailable("正式排班人员结构无效")
                    if person.get("teamName") in (A_POST, DISPATCH_POST):
                        members.append({field: person.get(field) for field in
                                        ("teamName", "userName", "userAccount", "mobilePhone")})
            result[shift] = members
        return result


class SiteDutyProvider:
    source = "upstream"

    def __init__(self, callback=None):
        self.callback = callback

    def roster(self, day, handover_date=None, scenario="sample"):
        return validate_roster((self.callback or site_adapters.get_duty)(day))


def build_duty_provider(settings):
    if settings.runtime_mode == "demo":
        return SampleDutyProvider(settings.data_dir)
    if not settings.tgc_provider:
        return SiteDutyProvider()
    try:
        module, name = settings.tgc_provider.rsplit(":", 1)
        get_tgc = getattr(importlib.import_module(module), name)
        if not callable(get_tgc):
            raise TypeError()
    except Exception:
        raise ValueError("OPS_TGC_PROVIDER 必须指向有效的 模块名:函数名") from None
    return SiteDutyProvider(ScheduleDutyProvider(get_tgc).roster)
