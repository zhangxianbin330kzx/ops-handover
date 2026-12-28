export const infoTitles = {maintenance:'维护通告', alert_events:'生产事件', rights:'高权工单'};

export function orderedReviewKeys(coreKeys, groups) {
  return ['inspection','alerts','alert_events','batch','changes','rights','maintenance','todos']
    .filter(key => coreKeys.includes(key) || Boolean(groups?.[key]));
}

export function rightsSummary(data) {
  const count = Object.values(data.systems).filter(value => value > 0).length;
  return infoTitles.rights+' '+data.orders.length+' 个 · 权限申请涉及 '+count+' 个系统';
}

export function systemCounts(data, limit) {
  const entries = Object.entries(data.systems);
  const visible = entries.slice(0,limit);
  const text = visible.map(([name,count]) => name+'x'+count).join('、');
  return entries.length > visible.length ? text+'，另有 '+(entries.length-visible.length)+' 个系统' : text;
}
