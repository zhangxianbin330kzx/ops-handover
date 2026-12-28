// Keep the explicit filler rule aligned with backend/app/reason_validation.py.
const vaguePhrases = [
  '已处理','已检查','已核实','已确认','已跟进','已解决','已恢复','已完成','已知悉',
  '正常','无异常','暂无异常','待查','原因待查','根因待查','原因不明','暂不清楚',
  '继续观察','待观察','观察中','处理中','检查中','核实中','同上','暂无','无',
];
const vagueText = new RegExp('^(?:'+vaguePhrases.join('|')+')+$','u');
const placeholder = /[【\[<]\s*(?:请填写|待填写|待补充|请补充)(?:[:：\s][^】\]>]*)?[】\]>]/u;

export function reasonError(value) {
  if (!value.trim()) return '';
  const text = value.normalize('NFKC');
  if (placeholder.test(text)) return '模板仍有未填写的占位符，请替换为实际情况；不适用的行可删除，根因未查明时请填写排查进展。';
  const compact = text.replace(/[\p{P}\p{S}\p{Z}\p{C}\s]/gu,'');
  if (!compact) return '说明只有标点或符号，请填写异常对象、具体原因或排查进展。';
  if (vagueText.test(compact)) return '说明只有“已处理、已检查、待查”等空泛结论，请补充具体原因、检查对象、处理动作或当前结果；根因未查明可以如实填写排查进展。';
  return '';
}

export const reasonTemplates = {
  inspection:'异常对象与现象：【请填写：系统、巡检规则及发现的现象】\n原因或排查进展：【请填写：具体原因；未查明时写已检查的项目与发现】\n处置与当前结果：【请填写：具体动作、复查结果或当前状态】\n后续安排：【请填写：仍需跟进的事项与安排；不适用可删除此行】',
  alerts:'告警对象与影响：【请填写：告警涉及的系统、对象和已知影响】\n原因或排查进展：【请填写：具体原因；未查明时写排查进展】\n处置与当前状态：【请填写：处理动作及告警是否仍存在，尚未核实可如实说明】\n后续安排：【请填写：未恢复事项的跟进人及复查安排；不适用可删除此行】',
  batch:'异常批次与现象：【请填写：系统、机房、批次及阻塞或失败现象】\n原因或排查进展：【请填写：具体原因；未查明时写排查进展】\n处置与当前结果：【请填写：处理动作、剩余批次及异常当前状态】\n后续安排：【请填写：剩余风险和下一班动作；不适用可删除此行】',
};
