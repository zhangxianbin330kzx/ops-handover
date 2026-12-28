"""晚班高权工单与分系统统计采用独立的接口口径。"""
from ..errors import IntegrationNoData

LABEL = "高权工单"


def validate_rights(value):
    if isinstance(value, dict) and "code" in value:
        if type(value["code"]) is not int or value["code"] != 0:
            raise ValueError("高权工单查询失败")
        value = value["data"]
    if value is None:
        raise IntegrationNoData("权限申请查询未返回结果")
    orders = value["db_rightsApply_orders"]
    counts = value["sys_rightApply_orderCount"]
    if not isinstance(orders, list) or not all(isinstance(number, str) and number.strip() for number in orders):
        raise ValueError("工单清单格式异常")
    if not isinstance(counts, dict) or not all(isinstance(system, str) and system.strip()
            and type(count) is int and 0 <= count <= 2**53 - 1 for system, count in counts.items()):
        raise ValueError("分系统统计格式异常")
    return {"orders": [{"id": "rights-{}".format(i), "number": number} for i, number in enumerate(orders, 1)],
            "systems": counts}


def review_items(module):
    if module["status"] == "ok":
        orders = module["data"]["orders"]
        if orders:
            return [{"id": row["id"], "key": "rights", "title": row["number"],
                     "detail": "核对该工单的数据库权限申请", "bad": False} for row in orders]
        title = "确认本次无" + LABEL
        detail = "请同时查看分系统权限申请统计。"
    else:
        title, detail = "知悉权限申请数据待核实", module["message"]
    return [{"id": "rights-review", "key": "rights", "title": title, "detail": detail, "bad": False}]


def rights_notice_lines(module):
    lines = ["", "【" + LABEL + "】"]
    if module["status"] != "ok":
        return lines + ["⚠️ " + module["message"] + ("，待核实" if "待核实" not in module["message"] else "")]
    orders, systems = module["data"]["orders"], module["data"]["systems"]
    lines.append("{} {} 个".format(LABEL, len(orders)) if orders else "本次无" + LABEL)
    if orders:
        lines.append("、".join(row["number"] for row in orders[:8]))
        if len(orders) > 8:
            lines.append("另有 {} 个，完整清单见平台。".format(len(orders) - 8))
    lines.append("权限申请涉及 {} 个系统".format(sum(count > 0 for count in systems.values())))
    if systems:
        lines.append("、".join("{}x{}".format(name, count) for name, count in systems.items()))
    return lines
