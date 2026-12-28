"""现场代码粘贴入口。返回约定见各函数；未接入必须明确报错，不能返回演示数据。"""
from .app.errors import IntegrationNotConfigured
# 按已提供的 requests + Bearer + SSE 示例调用，配置项见 site_config.py。
# 查询请求仍交由平台验证执行；此适配器不执行工具。
from .app.assistant_gateway import answer_assistant


def collect_inspection(day, handover):
    """返回巡检 list[dict]；成功无记录返回 []，查不到结果返回 None。"""
    raise IntegrationNotConfigured("请接入巡检查询")


def collect_alerts(day, handover):
    """返回告警 list[dict]；成功无记录返回 []，查不到结果返回 None。"""
    raise IntegrationNotConfigured("请接入告警查询")


def collect_changes(day, handover):
    """返回已有五个分组列表的对象；成功无记录也可返回 []。"""
    raise IntegrationNotConfigured("请接入变更查询")


def collect_todos(day, handover):
    """返回待办 list[dict]；成功无记录返回 []，查不到结果返回 None。"""
    raise IntegrationNotConfigured("请接入待办查询")


def get_tgc():
    """粘贴已有 SSO 登录代码并返回 TGC 字符串；不要在此记录凭据。"""
    raise IntegrationNotConfigured("请接入已有 SSO 登录方法")


def get_duty(day):
    """返回 day_shift/night_shift 列表；也可直接替换为已有排班查询代码。"""
    from .app.integrations.duty import ScheduleDutyProvider
    return ScheduleDutyProvider(get_tgc).roster(day)


def collect_online(day, handover):
    """在线流量可选来源；按文档结构返回，未提供接口时保留未接入状态。"""
    raise IntegrationNotConfigured("在线流量接口未接入")


def collect_maintenance(day, handover):
    """返回维护通告候选 list[dict]，由平台按窗口及当前时间进一步筛选。

    早班覆盖 day 当天；晚班覆盖 day 当天至次日 09:00（北京时间，不含截止时刻）。
    查询需包含与此范围重叠的跨日维护，不能只按开始日期等于 day 筛选。
    成功无记录时返回 []。
    """
    raise IntegrationNotConfigured("维护通告接口未接入")


def collect_alert_events(day, handover):
    """返回已筛选的生产事件列表（jiraKey 等字段），也兼容旧 eventContent 格式。"""
    raise IntegrationNotConfigured("生产事件接口未接入")


def collect_rights(day, handover):
    """晚班调用现场查询函数，返回高权工单的完整响应字典或其中的 data 字典。"""
    raise IntegrationNotConfigured("高权工单接口未接入")


def collect_batch(day, handover):
    """返回 system/region/is_abnormal/job_remains/ignore_detail 行列表。

    job_remains 已扣除忽略批次；ignore_detail 为原始文本，不重复解析或扣减。
    无数据返回 None 或 []；未接入保留此异常。旧 summary/details 摘要仍可读取。
    """
    raise IntegrationNotConfigured("批处理接口未接入")


def verify_robot_response(response):
    """按已提供的网关回执判定；data 为 null 不影响成功，未知码不猜测。"""
    if not 200 <= response.status_code < 300:
        return "unknown"
    try:
        body = response.json()
    except ValueError:
        return "unknown"
    if isinstance(body, dict) and body.get("retCode") == "0000":
        return "sent"
    # 尚无明确拒绝发送的返回码契约，不能将其他码直接标成可重试失败。
    return "unknown"
