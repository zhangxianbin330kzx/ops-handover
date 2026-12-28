"""变更统计只使用当前快照的完整清单，不受列表筛选、分页影响。"""
from .integrations.collection import GROUPS


def execution_mode(row):
    value = row.get("mode")
    return value if value in ("AUTO", "MANUAL") else "UNKNOWN"


def statistics(rows):
    total = len(rows)
    auto = sum(execution_mode(row) == "AUTO" for row in rows)
    manual = sum(execution_mode(row) == "MANUAL" for row in rows)
    return {"totalCount": total, "autoCount": auto, "manualCount": manual,
            "unknownModeCount": total - auto - manual,
            "autoPercent": round(100 * auto / total, 2) if total else None}


def automation_label(stats):
    if not stats["totalCount"]:
        return "—"
    if stats["unknownModeCount"] == stats["totalCount"]:
        return "待核实"
    label = "{:g}%".format(stats["autoPercent"])
    if stats["unknownModeCount"]:
        label += "（{} 条类型未提供）".format(stats["unknownModeCount"])
    return label


def snapshot_groups(snapshot):
    request = next((row for row in snapshot["requests"] if row["key"] == "changes"), None)
    if not request or request["status"] != "ok":
        return None
    values = snapshot["raw"].get("changes") or {}
    return [{"key": key, "label": label, **statistics(values.get(key, []))} for key, label in GROUPS]
