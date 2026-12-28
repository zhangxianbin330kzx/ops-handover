const isRecord = value => !!value && typeof value === 'object' && !Array.isArray(value);
const validName = value => typeof value === 'string' && value.trim().length > 0 && [...value.trim()].length <= 100;

export const batchIssueTypes = [
  {key:'failed', label:'失败'},
  {key:'overdue_start', label:'逾期未开始'},
  {key:'overdue_end', label:'逾期未结束'},
];

// 只识别约定的分类标题与空白分隔名称；无法解释的内容仍须展示原文。
export function parseBatchAbnormalDetail(value = '') {
  const headings = [...value.matchAll(/(?:^|\s)(失败|逾期未开始|逾期未结束)\s*[:：]/gu)];
  if (!headings.length) return {groups:[], hasUnparsed:!!value.trim()};
  const names = new Map();
  let hasUnparsed = !!value.slice(0, headings[0].index).trim();
  headings.forEach((heading,index) => {
    let body = value.slice(heading.index + heading[0].length, headings[index+1]?.index ?? value.length);
    // 其他“标题:内容”不能混入已知类别，尤其不能把未知状态当作批次名称。
    const unknown = body.search(/(?:^|\s)\S+\s*[:：]/u);
    if (unknown >= 0) { hasUnparsed = true; body = body.slice(0, unknown); }
    if (!names.has(heading[1])) names.set(heading[1], new Set());
    body.trim().split(/\s+/u).filter(Boolean).forEach(name => names.get(heading[1]).add(name));
  });
  return {groups:batchIssueTypes.filter(type => names.has(type.label)).map(type => ({
    ...type, batches:[...names.get(type.label)], count:names.get(type.label).size,
  })), hasUnparsed};
}

// 与采集端契约一致；不把缺字段、字符串数字或未知状态转换成正常值。
export function normalizeBatchRows(value) {
  if (!Array.isArray(value) || value.length > 200) return null;
  const rows = [], seen = new Set();
  let total = 0;
  for (const row of value) {
    if (!isRecord(row) || !validName(row.system) || !validName(row.region)
      || typeof row.is_abnormal !== 'boolean' || !Number.isSafeInteger(row.job_remains) || row.job_remains < 0
      || typeof row.ignore_detail !== 'string') return null;
    const {abnormal_detail = ''} = row;
    if (typeof abnormal_detail !== 'string') return null;
    const system = row.system.trim(), region = row.region.trim(), key = JSON.stringify([system,region]);
    total += row.job_remains;
    if (seen.has(key) || !Number.isSafeInteger(total)) return null;
    seen.add(key);
    rows.push({system, region, is_abnormal:row.is_abnormal, job_remains:row.job_remains, ignore_detail:row.ignore_detail, abnormal_detail});
  }
  return rows;
}

// 只汇总已经校验的行。忽略说明保留原文，仅用 trim 判断是否有内容。
export function batchSummary(value) {
  let ignoreIndex = 0;
  const rows = value.map(row => {
    const index = row.ignore_detail.trim() ? ++ignoreIndex : 0;
    return {...row, ignoreIndex:index, ignoreMark:index ? (index <= 20 ? String.fromCodePoint(0x2460+index-1) : '['+index+']') : '',
      completionLabel:row.job_remains === 0 ? '已完成' : '未完成', abnormalLabel:row.is_abnormal ? '有异常' : '无异常'};
  });
  const completedCount = rows.filter(row => row.job_remains === 0).length;
  return {rows, ignoredRows:rows.filter(row => row.ignoreIndex), systemCount:new Set(rows.map(row => row.system)).size,
    groupCount:rows.length, abnormalCount:rows.filter(row => row.is_abnormal).length, completedCount,
    unfinishedCount:rows.length-completedCount, remaining:rows.reduce((sum,row) => sum+row.job_remains,0), ignoredCount:ignoreIndex};
}
