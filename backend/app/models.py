"""请求校验，仅依赖标准库；保持接口字段、长度限制和未知字段拒绝规则。"""
from datetime import date, datetime
from uuid import UUID
import re

from .errors import DomainError
from .integrations.duty import CST

HANDOVERS = ("morning", "evening")
SCENARIOS = ("sample", "demo30", "empty", "partial", "failed")
GROUPS = ("all", "inspection", "alerts", "changes", "todos", "batch", "maintenance", "alert_events", "rights")
MISSING = object()


def invalid(message):
    raise DomainError(message, 422, "VALIDATION_ERROR")


def text(minimum=0, maximum=None, strip=True):
    def parse(value):
        if not isinstance(value, str):
            invalid("必须是字符串")
        try:
            value.encode("utf-8")
        except UnicodeError:
            invalid("字符串包含无效 Unicode 字符")
        value = value.strip() if strip else value
        if len(value) < minimum or (maximum is not None and len(value) > maximum):
            invalid("字符串长度不符合要求")
        return value
    return parse


def integer(minimum=None, maximum=None):
    def parse(value):
        if isinstance(value, bool) or not isinstance(value, (int, float, str)):
            invalid("必须是整数")
        if isinstance(value, str) and not re.fullmatch(r"[+-]?[0-9]+", value.strip()):
            invalid("必须是整数")
        try:
            result = int(value)
        except (ValueError, OverflowError):
            invalid("必须是整数")
        if isinstance(value, float) and result != value:
            invalid("必须是整数")
        if (minimum is not None and result < minimum) or (maximum is not None and result > maximum):
            invalid("整数超出允许范围")
        return result
    return parse


def boolean(value):
    if isinstance(value, bool):
        return value
    if type(value) in (int, float) and value in (0, 1):
        return bool(value)
    if isinstance(value, str):
        if value.lower() in ("true", "1", "on", "yes", "t", "y"):
            return True
        if value.lower() in ("false", "0", "off", "no", "f", "n"):
            return False
    invalid("必须是布尔值")


def choice(options):
    def parse(value):
        if not isinstance(value, str) or value not in options:
            invalid("必须是允许的选项之一")
        return value
    return parse


def nullable(parser):
    return lambda value: None if value is None else parser(value)


def uuid_value(value):
    if isinstance(value, UUID):
        return value
    if isinstance(value, str):
        try:
            return UUID(value.strip())
        except ValueError:
            pass
    invalid("必须是有效 UUID")


def day_value(value):
    if type(value) is date:
        return value
    # Python 3.7.0 的日期解析须先限制为 ASCII 日期，避免无效 Unicode 触发底层异常。
    if isinstance(value, str) and re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value.strip()):
        try:
            return date.fromisoformat(value.strip())
        except ValueError:
            pass
    invalid("日期必须为有效的 YYYY-MM-DD")


def array(parser, minimum=0, maximum=None):
    def parse(value):
        if not isinstance(value, list):
            invalid("必须是列表")
        if len(value) < minimum or (maximum is not None and len(value) > maximum):
            invalid("列表条数超出允许范围")
        return [parser(item) for item in value]
    return parse


def picks(value):
    if not isinstance(value, dict) or set(value) - {"outgoing", "incoming"}:
        invalid("人员选择只能包含 outgoing 和 incoming")
    return {key: text()(item) for key, item in value.items()}


def reason_map(value):
    if not isinstance(value, dict):
        invalid("异常原因必须按事项标识提交")
    return {text(1, 100)(key): text(maximum=2000)(item) for key, item in value.items()}


def group_id(value):
    result = text(1, 200)(value)
    if not re.fullmatch(r"[0-9]+", result):
        invalid("群号必须为数字字符串")
    return result


def notice_content(value):
    result = nullable(text(maximum=100000, strip=False))(value)
    if result is not None and not result.strip():
        invalid("消息正文不能为空白；恢复自动生成请提交 null")
    return result


class Body:
    fields = {}
    defaults = {}

    def __init__(self, **values):
        fields, defaults = {}, {}
        for base in reversed(type(self).__mro__):
            fields.update(getattr(base, "fields", {}))
            defaults.update(getattr(base, "defaults", {}))
        if set(values) - set(fields):
            invalid("请求包含未允许的字段")
        for name, parser in fields.items():
            if name in values:
                value = values[name]
            elif name in defaults:
                default = defaults[name]
                value = default() if callable(default) else default
            else:
                invalid("缺少字段：" + name)
            try:
                setattr(self, name, parser(value))
            except DomainError as error:
                invalid(name + ": " + error.message)

    @classmethod
    def from_dict(cls, value):
        if not isinstance(value, dict):
            invalid("请求体必须是 JSON 对象")
        return cls(**value)

    def to_dict(self, exclude=()):
        def encode(value):
            if isinstance(value, Body):
                return value.to_dict()
            if isinstance(value, (UUID, date)):
                return str(value)
            if isinstance(value, list):
                return [encode(item) for item in value]
            if isinstance(value, dict):
                return {key: encode(item) for key, item in value.items()}
            return value
        return {key: encode(value) for key, value in vars(self).items() if key not in exclude}


class CreateHandover(Body):
    fields = {"request_id": uuid_value, "handover": choice(HANDOVERS),
              "handover_date": day_value, "scenario": choice(SCENARIOS)}
    defaults = {"handover_date": lambda: datetime.now(CST).date(), "scenario": "sample"}

    def __init__(self, **values):
        super().__init__(**values)
        if self.handover == "morning" and self.handover_date == date.min:
            invalid("晨间交接日期必须能计算前一天")


class OpenCurrentHandover(Body):
    fields = {"handover": nullable(choice(HANDOVERS))}
    defaults = {"handover": None}


class PushSettingsUpdate(Body):
    fields = {"group_id": group_id, "expected_version": integer(0)}


def reminder_contact(value):
    if value is MISSING or value is None:
        return value
    if not isinstance(value, dict) or set(value) != {"name", "mobilePhone"}:
        invalid("固定联系人须包含姓名和手机号")
    name, mobile = text(1, 60)(value["name"]), text(1, 32)(value["mobilePhone"])
    if re.search(r"[\x00-\x1f\x7f]", name):
        invalid("联系人姓名不能包含换行或控制字符")
    if not re.fullmatch(r"\+?[0-9]+", mobile):
        invalid("联系人手机号须为数字，可带开头的 + 号")
    return {"name": name, "mobilePhone": mobile}


class ReminderSettingsUpdate(Body):
    fields = {"enabled": boolean, "interval_minutes": integer(1, 1440), "expected_version": integer(0),
              "escalation_contact": reminder_contact,
              "max_reminders": lambda v: MISSING if v is MISSING else integer(1, 50)(v),
              "stop_after_hours": lambda v: MISSING if v is MISSING else integer(1, 168)(v)}
    defaults = {"escalation_contact": MISSING, "max_reminders": MISSING, "stop_after_hours": MISSING}


class CollectionSettingsUpdate(Body):
    fields = {"enabled": boolean, "interval_minutes": integer(1, 1440), "expected_version": integer(0)}


class RetentionSettingsUpdate(Body):
    fields = {"enabled": boolean, "retention_days": integer(1, 3650), "expected_version": integer(0)}


class Versioned(Body):
    fields = {"expected_version": integer(1)}


class ManagedRecord(Versioned):
    fields = {"id": uuid_value}


class ManageHandovers(Body):
    fields = {"action": choice(("trash", "restore")),
              "records": array(ManagedRecord.from_dict, minimum=1, maximum=100)}

    def __init__(self, **values):
        super().__init__(**values)
        if len({record.id for record in self.records}) != len(self.records):
            invalid("同一批次不能重复选择交接记录")


class NoticeUpdate(Versioned):
    fields = {"context": text(1, 200, strip=False), "content": notice_content}


class ManualTodo(Body):
    fields = {"id": nullable(uuid_value), "type": text(maximum=40), "sys": text(maximum=100),
              "title": text(1, 2000), "owner": text(1, 200), "deadline": text(maximum=100),
              "note": text(maximum=10000), "source": choice(("人工补充", "AI 演示"))}
    defaults = {"id": None, "type": "人工补充", "sys": "未指定", "deadline": "", "note": "", "source": "人工补充"}


class DraftUpdate(Versioned):
    fields = {"picks": picks, "manuals": array(ManualTodo.from_dict, maximum=200),
              "advice_state": nullable(choice(("adopt", "ignore"))),
              "brief_item_ids": nullable(array(text(), maximum=5)), "exception_reasons": reason_map,
              "collection_exceptions": reason_map}
    defaults = {"picks": dict, "manuals": list, "advice_state": None, "brief_item_ids": None,
                "exception_reasons": dict, "collection_exceptions": dict}

    def __init__(self, **values):
        super().__init__(**values)
        self.model_fields_set = set(values)


class Recollect(Versioned):
    fields = {"scenario": nullable(choice(SCENARIOS))}
    defaults = {"scenario": None}


class ApplyCollection(Versioned):
    fields = {"cache_id": text(1, 100)}


class CheckUpdate(Versioned):
    fields = {"item_id": text(1, 100), "checked": nullable(boolean), "note": nullable(text(maximum=10000))}
    defaults = {"checked": None, "note": None}


class BulkCheck(Versioned):
    fields = {"group": choice(GROUPS), "checked": boolean,
              "item_ids": nullable(array(text(1, 100), minimum=1, maximum=100)),
              "module_count": nullable(integer(1))}
    defaults = {"item_ids": None, "module_count": None}

    def __init__(self, **values):
        super().__init__(**values)
        if ("item_ids" in values) == ("module_count" in values):
            invalid("请提供所选核对项或明确的整模块待核对数量，不能同时提供")
        if self.item_ids is None and self.module_count is None:
            invalid("核对项和整模块待核对数量不能为空")
        if self.module_count is not None and (self.group not in ("inspection", "alerts", "changes", "todos") or not self.checked):
            invalid("整模块核对仅支持确认成功采集的业务模块")


class PushDelivery(Versioned):
    fields = {"image": nullable(text(maximum=12000000)),
              "failure_mode": choice(("success", "brief-failed", "notice-failed"))}
    defaults = {"image": None, "failure_mode": "success"}


class RejectHandover(Versioned):
    fields = {"category": text(1, 60), "reason": text(1, 2000)}


class RecollectModule(Versioned):
    fields = {"module": choice(("inspection", "alerts", "changes", "todos", "duty",
                                "online", "batch", "maintenance", "alert_events", "rights"))}


class ResolveDelivery(Versioned):
    fields = {"task_id": text(1, 200),
              "resolution": choice(("confirmed_sent", "confirmed_unsent")),
              "note": text(1, 1000)}


class ResumeReminder(Versioned):
    fields = {"note": text(0, 1000)}
    defaults = {"note": ""}
