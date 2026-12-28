import {sourceLabel, modeLabel, statusLabel, modeFromRecord, sourceState, coreSourceState, supplementalFromRecord, formatPercent, flowAvailable} from './sources.js';

/* 展示只消费当前采集快照；缺少来源时不回退演示值。 */
const OpsData = (() => {
  function switchState(value){
    if(value===true)return {kind:'ok',label:'已开启'};
    if(value===false)return {kind:'bad',label:'已关闭 · 需关注'};
    return {kind:'unknown',label:'未提供 · 待核实'};
  }
  function switchSummary(rows){
    if(!rows?.length)return '自动切换状态未提供';
    const opened=rows.filter(r=>r.autoSwitch===true).length,closed=rows.filter(r=>r.autoSwitch===false).length;
    return '自动切换：开启 '+opened+' · 关闭 '+closed+' · 未提供 '+(rows.length-opened-closed);
  }
  const groups = [
    ['preAuditList', '预审 / 审批'], ['todoCountList', '待实施'],
    ['doingList', '实施中'], ['finishedList', '已完成'], ['elseList', '其他']
  ];
  // V5.2 (B1): 白班与晚班新快照均纳入变更交接；若读取 V4.4 旧早上快照（requests 或 groups 不含 changes），自动兼容隐藏变更区不误报缺项。
  const keysForShift = (shift, record = null) => {
    if (shift === 'N' && record) {
      const reqs = record?.snapshot?.requests;
      const groups = record?.summary?.groups;
      const missingInReqs = Array.isArray(reqs) && !reqs.some(item => item.key === 'changes');
      const missingInGroups = groups && typeof groups === 'object' && Object.keys(groups).length > 0 && !('changes' in groups);
      if (missingInReqs || missingInGroups) return ['inspection','alerts','todos'];
    }
    return ['inspection','alerts','changes','todos'];
  };
  // 页面 shift=N 为晚班交给白班（早上交接，一般 8:00—9:15 左右），shift=D 为白班交给晚班（晚上交接，21:00 左右）。
  const handoverForShift = shift => shift==='N' ? 'morning' : 'evening';
  const handoverName = shift => shift==='N' ? '早上交接' : '晚上交接';
  // 交接时间不作限制，只决定页面默认选中哪次：北京时间 15:00 前默认早上交接，之后默认晚上交接。
  const defaultShift = (now = new Date()) => (now.getUTCHours()+8)%24 < 15 ? 'N' : 'D';
  const esc = value => String(value ?? '—').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  function text(value) {
    const input = String(value ?? '').replace(/^(?:\\[rn])+|(?:\\[rn])+$/g, '')
      .replace(/<br\s*\/?\s*>|<\/p>/gi, '\n');
    const doc = new DOMParser().parseFromString(input, 'text/html');
    doc.querySelectorAll('script,style,iframe,object').forEach(node => node.remove());
    return (doc.body.textContent || '').replace(/\n[ \t]+/g, '\n').replace(/\n{3,}/g, '\n\n').trim();
  }
  function fromRaw(raw, shift = 'D', includeChanges = null) {
    const hasChanges = includeChanges !== null ? Boolean(includeChanges) : (shift !== 'N' || (raw != null && 'changes' in raw));
    const result = {inspection:[], alerts:[], changes:[], todos:[], groups:[], errors:[], warnings:[], includeChanges:hasChanges};
    for (const [key, label] of [['inspection','北极星'], ['alerts','告警'], ['todos','待办']]) {
      if (!Array.isArray(raw[key]) || raw[key].some(row => !row || typeof row !== 'object' || Array.isArray(row))) result.errors.push(label);
      else result[key] = structuredClone(raw[key]);
    }
    if (!result.includeChanges) return result;
    const changes = raw.changes;
    if (Array.isArray(changes) && changes.length === 0) {
      result.groups = groups.map(([key, label]) => ({key, label, rows:[]}));
    } else if (changes && !Array.isArray(changes) && typeof changes === 'object' && groups.every(([key]) => Array.isArray(changes[key]) && changes[key].every(row => row && typeof row === 'object' && !Array.isArray(row)))) {
      result.groups = groups.map(([key, label]) => {
        const rows = structuredClone(changes[key]);
        if (changes[key+'Count'] !== undefined && changes[key+'Count'] !== rows.length) result.warnings.push(label+'：返回数量与列表长度不一致，展示按记录数计算。');
        return {key, label, rows};
      });
      result.changes = result.groups.flatMap(g => g.rows.map(row => ({...row, group:g.label})));
    } else result.errors.push('变更');
    return result;
  }
  function pending(shift = 'D') {
    return {inspection:[], alerts:[], changes:[], todos:[], groups:[], errors:[], warnings:[], pending:true, includeChanges:true, duty:{status:'loading', handover:handoverForShift(shift)}};
  }
  const shiftNames = {day_shift:'白班', night_shift:'晚班'};
  const isRecord = value => !!value && typeof value === 'object' && !Array.isArray(value);
  function previousDay(iso) {
    const time = Date.parse(iso+'T00:00:00Z');
    return Number.isNaN(time) ? null : new Date(time-86400000).toISOString().slice(0, 10);
  }
  // 交班方 outgoing、接班方 incoming 的班次和排班日期必须符合本次交接，防止把当晚晚班当成早上交接的交班人。
  function dutyFromRaw(raw, shift = 'D') {
    const handover = handoverForShift(shift);
    const day = isRecord(raw) && /^\d{4}-\d{2}-\d{2}$/.test(raw.handover_date) ? raw.handover_date : null;
    const expected = handover === 'morning'
      ? {outgoing:['night_shift', previousDay(day)], incoming:['day_shift', day]}
      : {outgoing:['day_shift', day], incoming:['night_shift', day]};
    const valid = day && raw.handover === handover && Object.entries(expected).every(([role, [shiftKey, dutyDate]]) => {
      const side = raw[role];
      return isRecord(side) && side.shift === shiftKey && side.duty_date === dutyDate && typeof side.note === 'string'
        && Array.isArray(side.members) && side.members.every(isRecord) && (side.person === null || isRecord(side.person));
    });
    if (!valid) return {status:'error', handover};
    return {status:'ok', handover, handoverDate:day, outgoing:structuredClone(raw.outgoing), incoming:structuredClone(raw.incoming)};
  }
  function dateLabel(iso) {
    const [, month, day] = iso.split('-');
    return Number(month)+'月'+Number(day)+'日';
  }
  const memberKey = member => (member.teamName || '')+'|'+(member.userAccount || member.userName || '');
  const postLabel = teamName => /A岗$/.test(teamName || '') ? 'A 岗' : /调度$/.test(teamName || '') ? '调度' : (teamName || '未提供岗位');
  // 默认人选由该次排班快照确定。手动选择仅在对应班次仍可匹配时优先使用。
  function rolePerson(duty, role) {
    if (!duty || duty.status === 'loading') return {kind:'loading', name:'读取中', source:'正在读取值班人员'};
    if (duty.status !== 'ok') return {kind:'error', name:'获取失败', source:'值班人员获取失败'};
    const side = duty[role], label = dateLabel(side.duty_date)+shiftNames[side.shift];
    const person = side.members.find(member => memberKey(member) === duty.picks?.[role]) || side.person;
    if (!person) return {kind:'pending', name:'待指定', source:label+'：'+(side.note || '未选定交接人')};
    return {kind:'ok', name:person.userName || '—', account:person.userAccount || '—', source:label+' '+postLabel(person.teamName),
      key:memberKey(person), picked:!side.person || memberKey(side.person) !== memberKey(person)};
  }
  function roleOptions(duty, role) {
    return duty?.status === 'ok' ? duty[role].members.map(member => ({key:memberKey(member), name:member.userName || '—', post:postLabel(member.teamName)})) : [];
  }
  function roleLine(duty) {
    const show = role => { const p = rolePerson(duty, role); return p.name+(['ok','pending'].includes(p.kind) ? '（'+p.source+'）' : ''); };
    return '交班人：'+show('outgoing')+' → 接班人：'+show('incoming');
  }
  function state(model, key, manual = []) {
    if (key==='changes' && model.includeChanges===false) return {kind:'na', message:'本班次不涉及变更交接'};
    const labels = {inspection:'北极星', alerts:'告警', changes:'变更', todos:'待办'};
    const displayLabel = {inspection:'北极星巡检情况',alerts:'告警大屏监控'}[key] || labels[key];
    if (model.pending) return {kind:'loading', message:displayLabel+'数据加载中'};
    const request = model.sourceStates?.[key];
    if (request && request.status !== 'ok') return {kind:request.status==='error'?'error':'unknown',
      statusLabel:statusLabel(request.status), message:displayLabel+'：'+statusLabel(request.status)+'；'+request.message};
    if (model.errors.includes(labels[key])) return {kind:'error', message:displayLabel+'数据获取失败'};
    const n = model[key].length + (key === 'todos' ? manual.length : 0);
    const empty = {inspection:'北极星巡检正常', alerts:'告警大屏监控无告警信息', changes:'今日无变更信息', todos:'当前无待办事项'};
    return {kind:n ? (key === 'inspection' ? 'bad' : 'info') : 'ok', message:n ? ({inspection:'北极星巡检异常 '+n+' 项',alerts:'告警大屏监控告警 '+n+' 条',changes:'变更信息 '+n+' 条',todos:'当前待办事项 '+n+' 条'})[key] : empty[key]};
  }
  function overview(model) {
    if (model.pending) return '正在读取采集数据';
    if (model.errors.length || Object.values(model.sourceStates || {}).some(item=>item.status!=='ok')) return '部分数据未获取，请核对来源状态';
    return model.inspection.length ? '北极星巡检存在异常，请重点核对' : '北极星巡检正常，其他事项见各区块';
  }
  function breakdown(rows, key) {
    const counts = new Map();
    rows.forEach(row => counts.set(row[key] ?? '未提供', (counts.get(row[key] ?? '未提供') || 0)+1));
    return [...counts].map(([value, n]) => value+' '+n+' 条').join(' · ');
  }
  function shortText(value, limit = 64) {
    const chars = [...String(value ?? '').replace(/\s+/g, ' ').trim()];
    return chars.length > limit ? chars.slice(0, limit).join('')+'…' : chars.join('');
  }
  function todoSummary(value) {
    // 样例常以原始日志开头、以交接说明收尾；摘取末段，避免时间戳挤掉事项。
    const paragraphs = text(value).split(/\n\s*\n/).filter(part => part.trim());
    let summary = paragraphs.at(-1) || '';
    // 结尾只有一句简短处置时，保留相邻的短段上下文，例如“提单清理”对应的分区。
    const previous = paragraphs.at(-2);
    if ([...summary].length < 32 && previous && [...previous+' '+summary].length <= 96) summary=previous+' '+summary;
    return shortText(summary,96) || '事项描述未提供';
  }
  function handoverPeriod(duty, shift) {
    if (duty?.status !== 'ok') return '日期待确认 · '+(shift==='N'?'21:00—次日09:00（晚班）':'09:00—21:00（白班）');
    const date = iso => {const [year,month,day]=iso.split('-');return year+'年'+Number(month)+'月'+Number(day)+'日';};
    return shift==='N'
      ? date(duty.outgoing.duty_date)+' 21:00 至 '+date(duty.handoverDate)+' 09:00（晚班）'
      : date(duty.outgoing.duty_date)+' 09:00—21:00（白班）';
  }
  // 图片与文字共用摘要模型；原始明细继续保留在工作台和综合报表中。
  function briefData(model, manual = [], shiftName = '白班') {
    const shift = shiftName === '白班' ? 'D' : 'N';
    const supplemental = model.supplemental || supplementalFromRecord({});
    const metric = key => {
      const st = state(model, key, manual);
      return {...st, count:['error','loading','unknown'].includes(st.kind) ? null : model[key].length+(key==='todos'?manual.length:0)};
    };
    const inspection = metric('inspection'), alerts = metric('alerts'), todos = metric('todos');
    const statuses = new Map();
    if (alerts.count !== null) model.alerts.forEach(row => {
      const status = String(row.status ?? '').trim() || '状态未提供';
      statuses.set(status, (statuses.get(status) || 0)+1);
    });
    alerts.statuses = [...statuses].map(([label,count]) => ({label,count}));
    todos.items = [
      ...(todos.count === null ? [] : model.todos.map(row => ({label:row.jira_key || '待办工单', title:todoSummary(row.handover_content), owner:row.assignee || '未指定'}))),
      ...manual.map(row => ({label:row.source==='AI 演示'?'AI 演示补充':'本班补充', title:shortText(row.title), owner:row.owner || '未指定'}))
    ];
    return {
      title:'值班交接简报', shiftLine:shiftName+' · '+(shift==='D'?'09:00—21:00':'21:00—次日09:00'),
      scopeLine:(model.duty?.handoverDate || '日期待确认')+' · '+handoverName(shift),
      roleLine:roleLine(model.duty), roles:['outgoing','incoming'].map(key => rolePerson(model.duty,key)),
      inspection, alerts, online:supplemental.online, batch:supplemental.batch,
      maintenance:supplemental.maintenance, alert_events:supplemental.alert_events, rights:supplemental.rights,
      changes:model.includeChanges!==false ? {...metric('changes'), board:model.changeBoard || null, groups:model.groups.map(g => ({label:g.label,count:g.rows.length,
        stats:model.changeGroups?.find(stats=>stats.key===g.key)}))} : null,
      controls:model.operationalControls || null,
      todos,
      footer:(model.runtimeMode==='demo'?'演示数据 · ':'')+'缺失信息待核实，完整明细见交接工作台。'
    };
  }
  return {keysForShift, handoverForShift, handoverName, defaultShift, switchState, switchSummary, groups, esc, text, fromRaw, pending, dutyFromRaw, memberKey, rolePerson, roleOptions, roleLine, state, overview, breakdown, shortText, handoverPeriod, briefData,
    sourceLabel, modeLabel, statusLabel, modeFromRecord, sourceState, coreSourceState, supplementalFromRecord, formatPercent, flowAvailable};
})();

export default OpsData;
