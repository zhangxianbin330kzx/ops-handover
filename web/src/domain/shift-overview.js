import D from './ops-data.js';
import {batchSummary} from './batch.js';
import {titles} from './handover.js';

export const shortTitles={inspection:'巡检',batch:'批次',alerts:'告警',online:'交易流量',changes:'变更',todos:'待办',duty:'排班'};
export const impactFilters=[
  ['head_office','总行'],['nucc','网联'],['unionpay','银联'],['db_ddl','数据库 DDL'],['high_privilege','高权申请'],
];

// Unknown source states never participate in totals as a zero.
export function shiftOverview(record, supplemental) {
  const groups=record.summary?.groups || {};
  const states={...supplemental};
  for(const key of [...D.keysForShift(record.handover==='morning'?'N':'D',record),'duty']){
    const source=D.coreSourceState(record,key);
    states[key]=source.status==='ok' && groups[key]?.request_status && groups[key].request_status!=='ok'
      ? {...source,status:groups[key].request_status,message:'采集结果不完整，请核实。'}:source;
  }
  const count=key=>states[key]?.status==='ok'?groups[key]?.record_total??null:null;
  const batch=states.batch?.status==='ok' && Array.isArray(states.batch.data)?batchSummary(states.batch.data):null;
  const changes=states.changes?.status==='ok'?record.change_board:null;
  const todos=count('todos')===null?null:groups.todos;
  const priority=todos?.level_counts || {};
  const controls=record.operational_controls;
  const totals=changes?.totals;
  const metrics=[
    {key:'exceptions',label:'待补异常原因',value:null,meta:[]},
    {key:'changes',label:'未完成变更',value:totals?.unfinished_count,
      meta:totals?[['执行中',totals.in_progress_count],['未开始',totals.not_started_count]]:[],
      empty:states.changes?.status==='ok'?'暂无进度统计':D.statusLabel(states.changes?.status)},
    {key:'todos',label:'值班待办',value:count('todos'),meta:todos?[['紧急',priority['紧急']||0],['高优',priority['高']||0]]:[],empty:D.statusLabel(states.todos?.status)},
    {key:'controls',label:'告警屏蔽',value:controls?.active_silences,meta:controls?[['已超期',controls.overdue_silences],['期限内',Math.max(0,controls.active_silences-controls.overdue_silences)]]:[]},
  ].filter(item=>item.key!=='changes'||states.changes);
  return {metrics,states,batch,count,changes,totals,todos,controls};
}

export function reasonGroups(items) {
  const groups=new Map();
  for (const item of items) {
    if(!groups.has(item.group))groups.set(item.group,[]);
    groups.get(item.group).push(item);
  }
  return Array.from(groups,([key,rows])=>({key,rows,count:rows.length,label:shortTitles[key]||titles[key]||key}));
}

export function focusList(record, overview, missing, failures, preparing) {
  const rows=[];
  const add=(key,tag,title,detail,label,action,value,required=false)=>rows.push({key,tag,title,detail,label,action,value,required});
  const {states,changes,todos,controls}=overview;
  for(const source of failures){
    add('failure-'+source.key,'必填',source.label+'采集异常',source.message,
      source.key==='duty'?'重新采集':'填写说明',source.key==='duty'?'refresh':'gaps',source.key,true);
  }
  if(preparing && !failures.some(s=>s.key==='duty') && ['incoming','outgoing'].some(k=>record.people?.[k]?.kind!=='ok')){
    add('people','必填','交接人员待确认','核实本班的交班人和接班人','选择人员','people',null,true);
  }
  if(preparing)for(const {key,count,rows} of reasonGroups(missing)){
    const name=({inspection:'北极星巡检',alerts:'监控告警',batch:'批次监控'})[key]||titles[key];
    const detail=key==='batch'?rows.map(r=>r.system||r.title).join('、'):rows.map(r=>r.title).join('、');
    add('reason-'+key,'必填',name+' · '+count+' 项异常',detail,'填写原因','reasons',key,true);
  }
  for(const [key,state] of Object.entries(states)){
    if(state.status!=='ok' && !failures.some(f=>f.key===key)){
      add('source-'+key,'采集',(shortTitles[key]||titles[key])+' · '+D.statusLabel(state.status),state.message,
        '查看来源','open','about');
    }
  }
  if(controls?.overdue_silences){
    const first=record.operational_control_items?.find(item=>item.is_overdue);
    add('silence','超期',controls.overdue_silences+' 条告警屏蔽已超期',
      first?[first.system_code,first.expected_restore_at && '应于 '+first.expected_restore_at.slice(5,16)+' 恢复',first.operator].filter(Boolean).join(' · '):'请核实是否已恢复监控',
      '查看屏蔽','controls');
  }
  const risk=changes?.buckets?.risk_blocked ?? changes?.totals?.risk_blocked_count;
  if(risk){
    const systems=[...(changes.core_systems||[]),...(Array.isArray(changes.other_systems)?changes.other_systems:[])].filter(item=>item.risk_blocked_count).map(item=>item.system);
    add('risk','风险',risk+' 单变更阻塞或延期',systems.length?systems.join('、'):'核实计划窗口及后续动作','查看变更','bucket','risk_blocked');
  }
  const urgent=todos?.level_counts?.['紧急'];
  if(urgent){
    const first=todos?.preview?.find(item=>item.urgency==='紧急');
    add('urgent','紧急',urgent+' 条紧急待办',first?.title||'请确认责任人与下一步动作','查看待办','open','todos');
  }
  if(record.inherited_reason_ids?.length && preparing) {
    for(const group of reasonGroups((record.exception_items||[]).filter(x=>record.inherited_reason_ids.includes(x.id)))){
      add('inherited-'+group.key,'沿用',group.label+' · '+group.count+' 项原因已沿用','重采后请核实原说明是否仍适用','核实原因','reasons',group.key);
    }
  }
  return rows;
}
