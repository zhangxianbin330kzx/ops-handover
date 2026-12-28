"""Reject explicit filler text without trying to infer whether a cause is true."""
import re
import unicodedata


VAGUE_PHRASES = (
    "已处理", "已检查", "已核实", "已确认", "已跟进", "已解决", "已恢复", "已完成", "已知悉",
    "正常", "无异常", "暂无异常", "待查", "原因待查", "根因待查", "原因不明", "暂不清楚",
    "继续观察", "待观察", "观察中", "处理中", "检查中", "核实中", "同上", "暂无", "无",
)
VAGUE_TEXT = re.compile("(?:" + "|".join(map(re.escape, VAGUE_PHRASES)) + ")+")
PLACEHOLDER = re.compile(r"[【\[<]\s*(?:请填写|待填写|待补充|请补充)(?:[:：\s][^】\]>]*)?[】\]>]")


def reason_error(value):
    """An empty value deliberately clears a reason and remains blocked at submit."""
    if not value.strip():
        return ""
    text = unicodedata.normalize("NFKC", value)
    if PLACEHOLDER.search(text):
        return "模板仍有未填写的占位符，请替换为实际情况；不适用的行可删除，根因未查明时请填写排查进展。"
    compact = "".join(character for character in text
                      if not character.isspace() and unicodedata.category(character)[0] not in "PSZC")
    if not compact:
        return "说明只有标点或符号，请填写异常对象、具体原因或排查进展。"
    if VAGUE_TEXT.fullmatch(compact):
        return "说明只有“已处理、已检查、待查”等空泛结论，请补充具体原因、检查对象、处理动作或当前结果；根因未查明可以如实填写排查进展。"
    return ""
