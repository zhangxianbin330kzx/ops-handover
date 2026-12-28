export function changeTitle(row) {
  return typeof row?.title === 'string' ? row.title.trim() : '';
}

export function executionMode(value) {
  return value === 'AUTO' ? {key:'AUTO',label:'自动',tone:'auto'}
    : value === 'MANUAL' ? {key:'MANUAL',label:'手动',tone:'manual'}
    : {key:'UNKNOWN',label:'未提供',tone:'unknown'};
}

function minutes(value) {
  if (value === null || value === undefined || value === '') return null;
  if (!['number','string'].includes(typeof value) || String(value).trim() === '') return NaN;
  const number = Number(value);
  return Number.isFinite(number) && number >= 0 ? number : NaN;
}

export function durationLabel(value) {
  const number = minutes(value);
  return number === null ? '未提供' : Number.isNaN(number) ? '待核实' : number+' 分钟';
}

export function durationDescription(value) {
  const number = minutes(value);
  if (!Number.isInteger(number) || number < 60) return durationLabel(value);
  return durationLabel(value)+'（'+Math.floor(number/60)+' 小时'+(number%60?' '+number%60+' 分钟':'')+'）';
}

// 百分比由后端基于完整快照计算；这里仅格式化，不用当前页或筛选结果重算。
export function automationLabel(stats) {
  if (!stats) return '待核实';
  if (!stats.totalCount) return '—';
  if (stats.unknownModeCount === stats.totalCount || stats.autoPercent === null) return '待核实';
  return stats.autoPercent+'%'+(stats.unknownModeCount?'（'+stats.unknownModeCount+' 条类型未提供）':'');
}
