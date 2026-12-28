// Exact labels only: unknown source codes and compound descriptions stay neutral.
const tones = new Map([
  ['待实施','scheduled'],
  ...['正常','无异常','已完成','已关闭','已恢复','事件恢复','已核对','已采集','已获取','交接已完成','已带批注完成交接','推送成功'].map(label => [label,'success']),
  ...['异常','有异常','失败','获取失败','故障告警','严重','紧急','已退回，待补充','推送失败，可重试'].map(label => [label,'danger']),
  ...['待办','待处理','未关闭','未完成','待核实','无数据待核实','状态待核实','警告','预审','审批中','待审批','待预审','待核对','未核对','待交班人发起','待完成本轮推送','待接班人核对确认','结果未知，需核实','回执不完整，需核实'].map(label => [label,'warning']),
  ...['处理中','实施中','执行中','处理进展','本班补充','提示','正在发送，等待回执','模拟推送成功'].map(label => [label,'info']),
]);

export function summaryTone(label) { return tones.get(label) || 'neutral'; }

export function changeGroupTone(key) {
  return ({preAuditList:'warning',todoCountList:'scheduled',doingList:'info',finishedList:'success'})[key] || 'neutral';
}
