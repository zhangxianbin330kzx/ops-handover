import D from './ops-data.js';
import BriefImage from './brief-image.js';

import {infoTitles} from './handover-info.js';
import {changeTitle, executionMode, durationLabel} from './changes.js';

export const titles = {...infoTitles, inspection:'北极星巡检情况', alerts:'告警大屏监控', batch:'批次监控', changes:'变更交接', todos:'当前待办'};
export const shiftOf = record => record.handover === 'morning' ? 'N' : 'D';
export const timeText = value => value ? new Date(value).toLocaleString('zh-CN', {hour12:false, timeZone:'Asia/Shanghai'}) : '—';

export function modelFromRecord(record) {
  if (!record) return D.pending('N');
  const shift = shiftOf(record);
  const shiftKeys = D.keysForShift(shift, record);
  const model = D.fromRaw(record.snapshot.raw || {}, shift, shiftKeys.includes('changes'));
  model.runtimeMode = D.modeFromRecord(record);
  model.changeGroups = record.change_groups;
  model.changeBoard = record.change_board || null;
  model.operationalControls = record.operational_controls || null;
  model.sourceStates = Object.fromEntries(shiftKeys.map(key => [key,D.coreSourceState(record,key)]));
  for (const key of shiftKeys) {
    if(model.sourceStates[key].status!=='ok') {
      model[key]=[];
      if(key==='changes')model.groups=[];
    }
  }
  model.supplemental = D.supplementalFromRecord(record);
  model.duty = D.dutyFromRaw(record.snapshot.duty, shift);
  if(D.coreSourceState(record,'duty').status!=='ok')model.duty={status:'error',handover:record.handover};
  if (model.duty.status === 'ok') model.duty.picks = {...record.picks};
  model.fetchedAt = timeText(record.snapshot.fetched_at);
  return model;
}

export function imageSummary(record) {
  const model = modelFromRecord(record);
  const brief = D.briefData(model, record.manuals, shiftOf(record) === 'N' ? '晚班' : '白班');
  const upstream = brief.todos.count === null ? [] : (record.snapshot.items || []).filter(item => item.key === 'todos' && item.id !== 'todos-empty');
  const ids = [...upstream.map(item => item.id)];
  // Older saved records may not have confirmation IDs. They still support a first-page summary.
  while (ids.length < (brief.todos.count === null ? 0 : model.todos.length)) ids.push(undefined);
  ids.push(...record.manuals.map(item => item.id ? 'manual-' + item.id : undefined));
  const candidates = brief.todos.items.map((item, index) => ({...item, id:ids[index]}));
  const selectedIds = [...new Set(record.brief_item_ids || [])];
  const selected = selectedIds.map(id => candidates.find(item => item.id === id)).filter(Boolean);
  const missingSelectionCount = selectedIds.length - selected.length;
  const items = (selectedIds.length ? selected : candidates).slice(0, 5).map(item => ({
    ...item, title:D.shortText(item.title, 70), owner:D.shortText(item.owner, 24), label:D.shortText(item.label, 24),
  }));
  brief.todos = {...brief.todos, items, missingSelectionCount,
    selectionLabel:selectedIds.length ? '已选重点 ' + items.length + ' 条' : '前' + items.length + '条摘要',
    selectionWarning:[missingSelectionCount ? missingSelectionCount + ' 条已选待办已失效，请重新选择' : '', selected.length > 5 ? '已选重点超过 5 条，仅展示前 5 条' : ''].filter(Boolean).join('；'),
    displayNote:'展示 ' + items.length + ' / 共 ' + (brief.todos.count === null ? '未知' : brief.todos.count) + '，完整待办见工作台',
  };
  return {...brief, sourceLabel:D.modeLabel(model.runtimeMode)+' · '+D.sourceLabel(record.snapshot.source)};
}

export function renderImage(record) { return BriefImage.render(imageSummary(record)); }

export function itemRows(model, manuals, key) {
  const result = [];
  if (key === 'todos') for (const item of manuals) result.push({
    title:item.title, badges:['本班补充'], manual:item, fields:[['系统',item.sys],['责任人',item.owner],['期限',item.deadline || '未设置'],['来源',item.source]], body:item.note,
  });
  for (const row of model[key] || []) {
    if (key === 'inspection') result.push({title:row.system+' · '+row.rule_name,badges:['异常'],bad:true,fields:[['区域',row.region],['规则类型',row.rule_type],['检查时间',row.check_time],['关联人员',row.affiliated_person]],body:D.text(row.check_result)});
    if (key === 'alerts') result.push({title:row.alertKey,badges:[row.level,row.status],fields:[['系统',row.sproject],['IP / 微服务',row['ip/microservice']],['发生时间',row.createTime]],body:D.text(row.summary)});
    if (key === 'changes') result.push({title:row.orderId,badges:[row.orderStatus],fields:[...(changeTitle(row)?[['变更标题',changeTitle(row)]]:[]),['系统',row.system],['分组',row.group],
      ['执行类型',executionMode(row.mode).label],['预计总耗时',durationLabel(row.total_cost)],['提单人',row.beater],['执行人',row.executer],
      ['开始时间',row.beginTime],['结束时间',row.endTime]],body:row.basic_info_missing?'基本信息缺失：本工单仅在耗时接口中出现，已保留到其他分组。':''});
    if (key === 'todos') result.push({title:row.jira_key,badges:['接口待办',row.jira_status===0 ? 0 : row.jira_status || row.status],fields:[['经办人',row.assignee],['交接人',row.handover_by],['交接时间',row.handover_time],['项目 ID',row.project_id],['关联告警',row.handover_alertNo]],body:D.text(row.handover_content)+(row.remark?'\n备注：'+D.text(row.remark):'')});
  }
  return result;
}
