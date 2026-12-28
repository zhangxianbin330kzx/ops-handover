<script setup>
import {computed, ref, watch} from 'vue';
import D from '../domain/ops-data.js';
import {infoTitles, orderedReviewKeys} from '../domain/handover-info.js';
import {titles} from '../domain/handover.js';
import {batchSummary, parseBatchAbnormalDetail} from '../domain/batch.js';
import TrafficMatrix from './TrafficMatrix.vue';
import {Monitor, Tickets, ArrowRight, CircleCheck, Warning, QuestionFilled, Setting} from '@element-plus/icons-vue';
import {reasonError} from '../domain/reason-validation.js';
import ExceptionReasonPreview from './ExceptionReasonPreview.vue';
import {automationLabel} from '../domain/changes.js';
import {summaryTone, changeGroupTone} from '../domain/overview.js';
const props = defineProps({record:Object, shift:String, editable:Boolean, busy:Boolean});
const emit = defineEmits(['open','reasons','add','recollect-module','open-controls','open-issues','open-change-system','open-change-summary','open-change-impact']);
// Remember the last opened module locally; this does not mark any work as checked.
const selectedModule = ref('');
watch([() => props.record.id,() => props.shift], () => { selectedModule.value=''; });
function openModule(key) { selectedModule.value=key;emit('open',key); }
function openReasons(key) { selectedModule.value=key;emit('reasons',key); }
function addTodo() { selectedModule.value='todos';emit('add'); }
const keys = computed(() => orderedReviewKeys(D.keysForShift(props.shift, props.record),props.record.summary?.groups)
  .filter(key => !['batch','inspection','alerts'].includes(key)).sort((a,b)=>
    ['maintenance','alert_events','todos','changes','rights'].indexOf(a)-['maintenance','alert_events','todos','changes','rights'].indexOf(b)));
const groups = computed(() => props.record.summary.groups);
const reasonsByGroup = computed(() => {
  const groups = {};
  for (const item of props.record.exception_items || []) {
    (groups[item.group] ??= []).push(item);
  }
  return groups;
});
const supplemental = computed(() => D.supplementalFromRecord(props.record));
const batch = computed(() => supplemental.value.batch.status==='ok' && Array.isArray(supplemental.value.batch.data) ? batchSummary(supplemental.value.batch.data) : null);
const batchIssues = computed(() => {
  const rows=(batch.value?.rows || []).filter(row=>row.is_abnormal).map(row=>({...row,detail:parseBatchAbnormalDetail(row.abnormal_detail || '')}));
  const groups=new Map();
  for(const row of rows)for(const group of row.detail.groups)if(group.count)groups.set(group.key,{key:group.key,label:group.label,count:(groups.get(group.key)?.count || 0)+group.count});
  return {groups:[...groups.values()],unknown:rows.filter(row=>row.detail.hasUnparsed || !row.detail.groups.some(group=>group.count)).length};
});
const source = key => D.coreSourceState(props.record,key);
const count = key => groups.value[key]?.record_total || 0;
const failed = key => source(key).status !== 'ok' || groups.value[key]?.request_status !== 'ok';
const state = key => failed(key) ? (source(key).status==='error'?'error':'unknown') : key==='inspection' && count(key) ? 'bad' : 'ok';
const systems = key => (groups.value[key]?.systems || []).filter(value => value!=='未提供');
const rightsSystems = computed(() => Object.entries(supplemental.value.rights?.data?.systems || {}).filter(([,number])=>number>0));
const reasonItems = key => reasonsByGroup.value[key] || [];
const needsReason = item => !item.reason?.trim() || (['DRAFT','REJECTED'].includes(props.record.phase) && Boolean(reasonError(item.reason)));
const savedReasons = key => reasonItems(key).filter(item=>!needsReason(item)).length;
const pendingReasons = key => reasonItems(key).length-savedReasons(key);
const infoCount = key => key==='rights' ? supplemental.value[key].data.orders.length : supplemental.value[key].row_count ?? supplemental.value[key].data.length;
const infoEmpty = key => supplemental.value[key].status==='ok' && !infoCount(key);
const reasonProgress = computed(() => {
  const items=props.record.exception_gate_active===false ? [] : props.record.exception_items || [];
  return {total:items.length,done:items.filter(item=>!needsReason(item)).length,
    groups:Object.entries(reasonsByGroup.value).map(([key,rows])=>({key,label:titles[key],pending:rows.filter(needsReason).length})).filter(group=>group.pending)};
});
const batchState = computed(() => !batch.value ? 'unknown' : batch.value.abnormalCount ? 'bad' : batch.value.remaining ? 'warning' : 'ok');
const batchStateLabel = computed(() => !batch.value ? D.statusLabel(supplemental.value.batch.status) : batch.value.abnormalCount ? '有异常' : batch.value.remaining ? '未完成' : '已完成');
const changeBoard = computed(() => props.record.change_board || null);
const controlsSummary = computed(() => props.record.operational_controls || {active_silences:0, overdue_silences:0});
const controlsActiveTotal = computed(() => controlsSummary.value.active_silences || 0);
const controlsOverdueTotal = computed(() => controlsSummary.value.overdue_silences || 0);
const windowLabel = key => {
  if (key in supplemental.value) return supplemental.value[key]?.time_window?.label || '';
  return source(key)?.time_window?.label || '';
};
</script>

<template>
  <section v-if="reasonProgress.total" class="reason-progress-strip" :class="{complete:reasonProgress.done===reasonProgress.total}" aria-label="异常原因填写进度">
    <component :is="reasonProgress.done===reasonProgress.total?CircleCheck:Warning" class="progress-icon" aria-hidden="true" />
    <span>异常原因 <strong>{{ reasonProgress.done }} / {{ reasonProgress.total }}</strong> 已完善</span>
    <progress :value="reasonProgress.done" :max="reasonProgress.total" aria-label="已完善的异常原因" />
    <div class="reason-progress-links"><button v-for="group in reasonProgress.groups" :key="group.key" @click="openReasons(group.key)">{{ group.label }} · {{ group.pending }} 项{{ editable?'待完善':'待核实' }} <ArrowRight aria-hidden="true" /></button><span v-if="!reasonProgress.groups.length">原因已完善</span></div>
  </section>
  <section class="overview-workbench" aria-label="交接概览">
    <section class="monitoring-column" aria-labelledby="monitoring-title">
      <header class="region-heading"><div><span class="region-icon"><Monitor aria-hidden="true" /></span><h2 id="monitoring-title">运行监测</h2></div><button class="module-open traffic-detail-link" :aria-current="selectedModule==='online' ? 'true' : undefined" aria-label="查看交易流量监控详情" @click="openModule('online')">交易流量 <span v-if="supplemental.online.status==='ok'">· {{ supplemental.online.data.length }} 个系统</span><ArrowRight aria-hidden="true" /></button></header>
      <section class="traffic-section module-surface" data-module="online" :class="{'module-selected':selectedModule==='online'}">

        <template v-if="supplemental.online.status==='ok'">
          <TrafficMatrix :rows="supplemental.online.data" />
          <p class="switch-summary">{{ D.switchSummary(supplemental.online.data) }}<span>状态只读</span></p>
        </template>
        <p v-else class="source-unavailable">{{ supplemental.online.message }}</p>
      </section>
      <section class="monitor-summary" aria-label="监测摘要">
        <div class="monitor-table-heading" aria-hidden="true"><span>监测模块</span><span>本次结果</span><span>状态与说明</span><span>操作</span></div>
        <article class="monitor-row module-surface" data-module="batch" :class="{attention:batch?.abnormalCount,unavailable:!batch,'module-selected':selectedModule==='batch'}">
          <h3><button class="module-open card-open" :aria-current="selectedModule==='batch' ? 'true' : undefined" aria-label="查看批次监控详情" @click="openModule('batch')">批次监控</button><span class="monitor-state" :class="batchState"><component :is="batchState==='unknown'?QuestionFilled:batchState==='ok'?CircleCheck:Warning" aria-hidden="true" />{{ batchStateLabel }}</span><span v-if="windowLabel('batch')" class="window-tag" :title="windowLabel('batch')">{{ windowLabel('batch') }}</span></h3>
          <div class="monitor-value"><strong>{{ batch ? batch.remaining : '—' }}</strong><span>{{ batch ? '批未完成' : D.statusLabel(supplemental.batch.status) }}</span></div>
          <div class="monitor-facts">
            <template v-if="batch">
              <div class="summary-tags"><span>完成 <b>{{ batch.completedCount }}</b> / {{ batch.groupCount }} 组</span><span>未完成 <b>{{ batch.unfinishedCount }}</b> 组</span><span :class="{'summary-emphasis':batch.ignoredCount}">忽略涉及 {{ batch.ignoredCount }} 组</span></div>
              <div v-if="batchIssues.groups.length || batchIssues.unknown" class="batch-alert-summary"><button v-for="group in batchIssues.groups" :key="group.key" :class="{failed:group.key==='failed'}" @click="openModule('batch')">{{ group.label }} <strong>{{ group.count }}</strong></button><span v-if="batchIssues.unknown">{{ batchIssues.unknown }} 组明细待核实</span></div>
              <span v-else class="monitor-normal">无异常</span>
            </template>
            <template v-else-if="supplemental.batch.status==='ok'"><p>{{ D.shortText(supplemental.batch.data.summary || '摘要未提供',120) }}</p></template>
            <p v-else>{{ supplemental.batch.message }}</p>
          </div>
          <div class="monitor-actions"><button type="button" class="detail-action" @click="openModule('batch')">查看明细 <ArrowRight aria-hidden="true" /></button><button v-if="editable && supplemental.batch.status!=='ok'" type="button" class="retry-module-btn" :disabled="busy" @click.stop="emit('recollect-module','batch')">重试此模块</button><button v-if="reasonItems('batch').length" class="reason-action" :class="{pending:editable && pendingReasons('batch')}" @click="openReasons('batch')">{{ editable && pendingReasons('batch') ? pendingReasons('batch')+' 项待填原因' : '原因 '+savedReasons('batch')+'/'+reasonItems('batch').length }}</button></div>
        </article>
        <article v-for="key in ['inspection','alerts']" :key="key" class="monitor-row module-surface" :data-module="key" :class="{attention:state(key)==='bad',unavailable:failed(key),'module-selected':selectedModule===key}">
          <h3><button class="module-open card-open" :aria-current="selectedModule===key ? 'true' : undefined" :aria-label="'查看'+titles[key]+'详情'" @click="openModule(key)">{{ key==='inspection'?'北极星巡检':'告警大屏' }}</button><span v-if="failed(key) || key==='inspection'" class="monitor-state" :class="state(key)"><component :is="failed(key)?QuestionFilled:count(key)?Warning:CircleCheck" aria-hidden="true" />{{ failed(key)?D.statusLabel(source(key).status):count(key)?'有异常':'正常' }}</span><span v-if="windowLabel(key)" class="window-tag" :title="windowLabel(key)">{{ windowLabel(key) }}</span></h3>
          <div class="monitor-value"><strong>{{ failed(key)?'—':count(key) }}</strong><span>{{ key==='inspection'?'项异常':'条记录' }}</span></div>
          <div class="monitor-facts">
            <p v-if="failed(key)">{{ source(key).message }}</p>
            <p v-else-if="!count(key)" class="monitor-normal">{{ key==='inspection'?'本次巡检正常':'本次无相关记录' }}</p>
            <template v-else>
              <div class="summary-tags"><span v-for="(number,label) in groups[key].status_counts" :key="label" class="summary-chip" :class="summaryTone(label)">{{ label }} <b>{{ number }}</b></span></div>
              <p v-if="key==='inspection'" class="monitor-context">{{ systems(key).slice(0,3).join(' / ') || '系统未提供' }}<template v-if="systems(key).length>3"> 等 {{ systems(key).length }} 个系统</template></p>
              <p v-else class="monitor-context">{{ windowLabel('alerts') ? '统计范围：'+windowLabel('alerts')+'（含已关闭）' : '含已关闭、已完成告警' }}</p>
            </template>
          </div>
          <div class="monitor-actions"><button class="detail-action" @click="openModule(key)">查看明细 <ArrowRight aria-hidden="true" /></button><button v-if="editable && failed(key)" type="button" class="retry-module-btn" :disabled="busy" @click.stop="emit('recollect-module',key)">重试此模块</button><button v-if="reasonItems(key).length" class="reason-action" :class="{pending:editable && pendingReasons(key)}" @click="openReasons(key)">{{ editable && pendingReasons(key) ? pendingReasons(key)+' 项待填原因' : '原因 '+savedReasons(key)+'/'+reasonItems(key).length }}</button></div>
        </article>
      </section>
    </section>
    <section class="handover-column" aria-labelledby="handover-title">
      <header class="region-heading"><div><span class="region-icon"><Tickets aria-hidden="true" /></span><h2 id="handover-title">交接事项</h2></div><span>本班待交代</span></header>
    <div class="handover-modules">
    <template v-for="key in keys" :key="key">
    <article v-if="infoTitles[key] && supplemental[key]" class="overview-card module-surface" :data-module="key" :class="{'module-selected':selectedModule===key,'info-card':key!=='rights','rights-card':key==='rights','empty-info':infoEmpty(key),'source-missing':supplemental[key].status!=='ok'}">
      <header>
        <div class="handover-module-heading"><h2><button class="card-open" :aria-current="selectedModule===key ? 'true' : undefined" :aria-label="'查看'+titles[key]+'详情'" @click="openModule(key)">{{ titles[key] }}</button></h2><span class="badge" :class="supplemental[key].status==='ok'?'subtle':supplemental[key].status==='error'?'error':'unknown'">{{ supplemental[key].status==='ok' ? (infoCount(key)>1?'共 ':'')+infoCount(key)+' '+(key==='rights'?'单':'条') : D.statusLabel(supplemental[key].status) }}</span><span v-if="windowLabel(key)" class="window-tag-inline">{{ windowLabel(key) }}</span></div>
        <span class="card-heading-meta"><button v-if="editable && supplemental[key].status!=='ok'" type="button" class="retry-module-btn card-secondary" :disabled="busy" @click.stop="emit('recollect-module',key)">重试</button><ArrowRight class="card-chevron" aria-hidden="true" /></span>
      </header>
      <p v-if="infoEmpty(key)" class="card-summary info-empty">本次无{{ titles[key] }}</p>
      <template v-else-if="key==='rights' && supplemental[key].status==='ok'">
        <div class="summary-tags rights-system-tags"><span class="summary-note">涉及 {{ rightsSystems.length }} 个系统</span><span v-for="[name,number] in rightsSystems.slice(0,4)" :key="name" class="summary-chip info">{{ name }} <b>×{{ number }}</b></span><span v-if="rightsSystems.length>4" class="summary-note">另 {{ rightsSystems.length-4 }} 个系统</span></div>
      </template>
      <ul v-else-if="supplemental[key].status==='ok'" class="card-info-list">
        <li v-for="(row,index) in supplemental[key].data.slice(0,1)" :key="index" :class="key==='maintenance'?'info':summaryTone(row.preview_status || row.preview_category)">
          <div class="info-title-line"><div class="info-title-copy"><span v-if="row.preview_system" class="info-system">{{ row.preview_system }}</span><strong>{{ row.preview_title || row.summary_line }}</strong></div><span v-if="row.preview_status" class="summary-chip" :class="summaryTone(row.preview_status)">{{ row.preview_status }}</span></div>
          <p v-if="row.preview_detail || row.impact_preview" class="info-description"><span>{{ key==='maintenance'?'影响范围':'情况说明' }}</span>{{ row.preview_detail || row.impact_preview }}</p>
          <div class="info-identifiers"><span v-if="row.preview_category">{{ row.preview_category }}</span><span v-if="row.preview_reference" class="info-reference">{{ row.preview_reference }}</span><span v-if="row.preview_time"><span class="info-label">{{ key==='maintenance'?'维护时段':'发生时间' }}</span>{{ row.preview_time }}</span><span v-else-if="row.preview_meta">{{ row.preview_meta }}</span></div>
        </li>
      </ul>
      <p v-else class="card-summary card-status">{{ supplemental[key].message }}</p>
    </article>
    <article v-else-if="key==='todos'" class="overview-card info-card todo-card module-surface" :data-module="key" :class="[state(key), {'module-selected':selectedModule===key,'empty-info':!failed(key) && !count(key),'source-missing':failed(key)}]">
      <header><div class="handover-module-heading"><h2><button class="card-open" :aria-current="selectedModule===key ? 'true' : undefined" aria-label="查看当前待办详情" @click="openModule(key)">当前待办</button></h2><span class="badge" :class="failed(key)?state(key):'subtle'">{{ failed(key)?D.statusLabel(source(key).status):(count(key)>1?'共 ':'')+count(key)+' 条' }}</span><span v-if="windowLabel('todos')" class="window-tag-inline">{{ windowLabel('todos') }}</span></div><span class="card-heading-meta"><button type="button" class="text-button card-secondary" @click.stop="emit('open-issues')">事项台账</button><button class="text-button card-secondary add-todo" :disabled="!editable" @click="addTodo()">＋ 补充待办</button><button v-if="editable && failed(key)" type="button" class="retry-module-btn card-secondary" :disabled="busy" @click.stop="emit('recollect-module','todos')">重试</button><ArrowRight class="card-chevron" aria-hidden="true" /></span></header>
      <p v-if="failed(key)" class="card-summary card-status">{{ source(key).message }}</p>
      <p v-else-if="!count(key)" class="card-summary info-empty">本次无待办事项</p>
      <template v-else>
        <ul class="card-info-list">
          <li v-for="row in groups.todos.preview.slice(0,3)" :key="row.id" :class="summaryTone(row.status)">
            <div class="info-title-line"><div class="info-title-copy"><span v-if="row.urgency" class="urgency-chip" :class="row.urgency==='紧急'?'danger':row.urgency==='高'?'warning':'info'">{{ row.urgency }}</span><span v-if="row.system && row.system!=='未提供'" class="info-system">{{ row.system }}</span><strong>{{ row.title }}</strong></div><span v-if="row.status && row.status!=='未提供'" class="summary-chip" :class="summaryTone(row.status)">{{ row.status }}</span></div>
            <p class="info-description">{{ row.detail || '事项描述未提供' }}</p>
            <div class="info-identifiers"><span v-if="row.reason_type" class="ledger-tag">{{ row.reason_type }}</span><span v-if="row.owner">{{ row.time_label==='办理期限'?'责任人':'经办人' }} {{ row.owner }}</span><span v-if="row.time"><span class="info-label">{{ row.time_label }}</span>{{ row.time }}</span></div>
          </li>
        </ul>
        <div v-if="count(key) > 3" class="card-more-cue"><button type="button" class="text-button card-secondary" @click="openModule('todos')">查看全部 {{ count(key) }} 条待办 →</button></div>
      </template>
    </article>
    <article v-else-if="key==='changes'" class="overview-card changes-card module-surface" :data-module="key" :class="[state(key),{'module-selected':selectedModule===key,'empty-info':!failed(key) && !count(key),'source-missing':failed(key)}]">
      <header><div class="handover-module-heading"><h2><button class="card-open" :aria-current="selectedModule===key ? 'true' : undefined" aria-label="查看变更交接详情" @click="openModule(key)">变更交接</button></h2><span class="badge" :class="failed(key)?state(key):'subtle'">{{ failed(key)?D.statusLabel(source(key).status):(count(key)>1?'共 ':'')+count(key)+' 条' }}</span><span v-if="windowLabel('changes')" class="window-tag-inline">{{ windowLabel('changes') }}</span></div><span class="card-heading-meta"><button v-if="!failed(key) && count(key)" type="button" class="ai-summary-btn card-secondary" @click.stop="selectedModule='changes';emit('open-change-summary')">✨ AI 变更汇总</button><button v-if="editable && failed(key)" type="button" class="retry-module-btn card-secondary" :disabled="busy" @click.stop="emit('recollect-module','changes')">重试</button><ArrowRight class="card-chevron" aria-hidden="true" /></span></header>
      <p v-if="failed(key)" class="card-summary card-status">{{ source(key).message }}</p>
      <p v-else-if="!count(key)" class="card-summary info-empty">本次无变更记录</p>
      <template v-else>
        <div v-if="changeBoard && changeBoard.total" class="change-board-strip">
          <div class="bucket-chips">
            <span v-if="changeBoard.totals" class="summary-chip info">变更 <b>{{ changeBoard.totals.change_count || 0 }}</b></span>
            <span v-if="changeBoard.totals" class="summary-chip scheduled">发布 <b>{{ changeBoard.totals.release_count || 0 }}</b></span>
            <span class="summary-chip success">已完成 <b>{{ changeBoard.totals?.completed_count ?? changeBoard.buckets.finished ?? 0 }}</b></span>
            <span class="summary-chip info">执行中 <b>{{ changeBoard.totals?.in_progress_count ?? changeBoard.buckets.in_progress ?? 0 }}</b></span>
            <span class="summary-chip warning">未开始 <b>{{ changeBoard.totals?.not_started_count ?? changeBoard.buckets.not_started ?? 0 }}</b></span>
            <span v-if="changeBoard.buckets.risk_blocked" class="summary-chip danger">阻塞/延期 <b>{{ changeBoard.buckets.risk_blocked }}</b></span>
            <span v-if="changeBoard.totals?.atom_total" class="summary-chip">原子 <b>{{ changeBoard.totals.atom_done }}/{{ changeBoard.totals.atom_total }}</b>（待执行 {{ changeBoard.totals.atom_pending }}）</span>
          </div>
          <div v-if="changeBoard.totals?.special_focus_count" class="impact-quick-strip" aria-label="重点机构与高危变更快览">
            <button v-if="changeBoard.totals.head_office_count" type="button" class="ov-imp org-hq card-secondary" @click.stop="selectedModule='changes';emit('open-change-impact','head_office')">🏛️ 总行 <b>{{ changeBoard.totals.head_office_count }}</b></button>
            <button v-if="changeBoard.totals.nucc_count" type="button" class="ov-imp org-nucc card-secondary" @click.stop="selectedModule='changes';emit('open-change-impact','nucc')">🌐 网联 <b>{{ changeBoard.totals.nucc_count }}</b></button>
            <button v-if="changeBoard.totals.unionpay_count" type="button" class="ov-imp org-cup card-secondary" @click.stop="selectedModule='changes';emit('open-change-impact','unionpay')">💳 银联 <b>{{ changeBoard.totals.unionpay_count }}</b></button>
            <button v-if="changeBoard.totals.db_ddl_count" type="button" class="ov-imp db-ddl card-secondary" @click.stop="selectedModule='changes';emit('open-change-impact','db_ddl')">🗄️ {{ changeBoard.totals.big_table_ddl_count ? '大表DDL' : '数据库' }} <b>{{ changeBoard.totals.db_ddl_count }}</b></button>
            <button v-if="changeBoard.totals.high_privilege_count" type="button" class="ov-imp high-priv card-secondary" @click.stop="selectedModule='changes';emit('open-change-impact','high_privilege')">🔑 高权申请 <b>{{ changeBoard.totals.high_privilege_count }}</b></button>
          </div>
          <div v-if="changeBoard.core_systems?.length" class="core-systems-mini" aria-label="9 大核心系统变更与发布概览">
            <button
              v-for="sys in changeBoard.core_systems"
              :key="sys.system"
              type="button"
              class="core-sys-pill card-secondary"
              :class="{idle:!sys.total_orders, risk:sys.risk_blocked_count>0}"
              :title="`${sys.system}：变更 ${sys.change_count} / 发布 ${sys.release_count}｜已完成 ${sys.completed_count} / 执行中 ${sys.in_progress_count} / 未开始 ${sys.not_started_count}｜自动 ${sys.auto_count} / 人工 ${sys.manual_count}｜原子 ${sys.atom_done}/${sys.atom_total}（待执行 ${sys.atom_pending}）`"
              @click.stop="selectedModule='changes';emit('open-change-system', sys.system)"
            >
              <span class="cs-head"><strong>{{ sys.system }}</strong><em>{{ sys.total_orders }}单</em></span>
              <span v-if="sys.total_orders" class="cs-meta">变{{ sys.change_count }} 发{{ sys.release_count }} · 原子{{ sys.atom_done }}/{{ sys.atom_total }}</span>
              <span v-else class="cs-meta idle-text">无变更</span>
              <span v-if="sys.special_focus_count" class="cs-impacts">
                <i v-if="sys.head_office_count" class="dot-tag org-hq">总行</i>
                <i v-if="sys.nucc_count" class="dot-tag org-nucc">网联</i>
                <i v-if="sys.unionpay_count" class="dot-tag org-cup">银联</i>
                <i v-if="sys.db_ddl_count" class="dot-tag db-ddl">{{ sys.big_table_ddl_count ? 'DDL' : 'DB' }}</i>
                <i v-if="sys.high_privilege_count" class="dot-tag high-priv">高权</i>
              </span>
            </button>
          </div>
          <ul v-if="changeBoard.in_progress_highlights?.length || changeBoard.not_started_highlights?.length" class="change-highlights">
            <li v-for="hi in (changeBoard.in_progress_highlights || []).slice(0,2)" :key="'ip-'+hi.orderId" class="hi-progress">
              <span class="hi-badge" :class="hi.risk_flags?.length?'danger':'info'">{{ hi.risk_flags?.[0] || hi.stage_label }}</span>
              <strong>{{ hi.orderId }}</strong>
              <span class="hi-sys">{{ hi.core_system || hi.system }}·{{ hi.order_category_label || '变更' }}</span>
              <span class="hi-step">{{ hi.current_step_summary }}</span>
              <b class="hi-pct">{{ hi.progress_percent }}%</b>
            </li>
            <li v-for="ns in (changeBoard.not_started_highlights || []).slice(0,2)" :key="'ns-'+ns.orderId" class="hi-waiting">
              <span class="hi-badge warning">未开始</span>
              <strong>{{ ns.orderId }}</strong>
              <span class="hi-sys">{{ ns.core_system || ns.system }}·{{ ns.order_category_label || '变更' }}</span>
              <span class="hi-step">{{ ns.not_started_reason || '等待计划窗口' }}</span>
            </li>
          </ul>
        </div>
        <div v-if="record.change_groups" class="change-summary-grid">
          <div v-for="group in record.change_groups.filter(group=>group.totalCount)" :key="group.key" class="change-group-summary"><span class="summary-chip" :class="changeGroupTone(group.key)">{{ group.label }} <b>{{ group.totalCount }}</b></span><button type="button" class="automation-summary card-secondary" :title="'自动化占比：'+automationLabel(group)" :aria-label="group.label+'，自动化占比：'+automationLabel(group)+'，查看变更明细'" @click="openModule(key)"><Setting aria-hidden="true" /><b>{{ automationLabel(group) }}</b></button></div>
        </div>
        <div v-else class="summary-tags"><span v-for="(number,label) in groups[key].status_counts" :key="label" class="summary-chip" :class="summaryTone(label)">{{ label }} <b>{{ number }}</b></span></div>
      </template>
      <ExceptionReasonPreview :editable="editable" :items="reasonsByGroup[key] || []" @open="openReasons(key)" />
    </article>
    </template>
    <article class="overview-card controls-card module-surface" :class="{'controls-overdue':controlsOverdueTotal>0}">
      <header>
        <div class="handover-module-heading">
          <h2><button type="button" class="card-open" @click="emit('open-controls')">告警屏蔽（静默规则）</button></h2>
          <span class="badge" :class="controlsOverdueTotal?'error':'subtle'">{{ controlsActiveTotal ? '生效中 ' + controlsActiveTotal + ' 项' : '无生效屏蔽' }}</span>
        </div>
        <span class="card-heading-meta"><ArrowRight class="card-chevron" aria-hidden="true" /></span>
      </header>
      <div class="controls-body">
        <div class="summary-tags">
          <span class="summary-chip" :class="controlsSummary.overdue_silences?'danger':'info'">生效中告警屏蔽 <b>{{ controlsSummary.active_silences || 0 }}</b><template v-if="controlsSummary.overdue_silences">（超期 {{ controlsSummary.overdue_silences }}）</template></span>
        </div>
        <p v-if="controlsOverdueTotal" class="controls-warn">⚠️ 有 {{ controlsOverdueTotal }} 项告警屏蔽已超过预计解除时间，请及时核实恢复。</p>
      </div>
    </article>
    </div>
    </section>
  </section>
</template>

<style scoped>
.summary-tags { display:flex; flex-wrap:wrap; align-items:center; gap:5px 7px; min-width:0; }
.summary-chip { display:inline-flex; align-items:baseline; gap:5px; padding:2px 7px; border-radius:5px; color:#61738b; background:#f0f3f7; font-size:11px; line-height:1.6; overflow-wrap:anywhere; }
.summary-chip b { font-size:12px; font-weight:650; font-variant-numeric:tabular-nums; }
.summary-chip.success { color:#24704f; background:#edf7f1; }
.summary-chip.scheduled { color:#654697; background:#f2ebfb; }
.summary-chip.danger { color:#b13450; background:#fff0f3; }
.summary-chip.warning { color:#946118; background:#fff5e3; }
.summary-chip.info { color:#38659c; background:#edf3fc; }
.summary-facts { display:grid; gap:8px; }
.summary-fact { display:flex; align-items:baseline; gap:10px; }
.summary-label { color:#8794a7; font-size:11px; white-space:nowrap; }
.system-name { color:#42638b; font-size:11.5px; }
.system-name + .system-name::before { content:' / '; color:#b3bdcb; margin-right:5px; }
.summary-note { color:#8794a7; font-size:11px; }
.card-summary p.summary-note { white-space:normal; margin-top:6px; }
.summary-note strong { color:#46617f; }
.summary-emphasis { color:#946118; }
.rights-system-tags { margin-top:8px; }
.card-info-list { list-style:none; padding:0; margin:0; font-size:11.5px; color:#687b94; line-height:1.65; }
.card-info-list li { --record-line:#c1cbd8; border-left:3px solid var(--record-line); padding-left:10px; }
.card-info-list li.success { --record-line:#88bda0; }
.card-info-list li.danger { --record-line:#d98b9e; }
.card-info-list li.warning { --record-line:#d6b47c; }
.card-info-list li.info { --record-line:#9ab8dc; }
.card-info-list li + li { margin-top:14px; }
.info-title-line { display:flex; align-items:flex-start; justify-content:space-between; gap:8px; }
.info-title-line > strong { min-width:0; color:#30496b; font-size:12px; font-weight:600; line-height:1.7; display:-webkit-box; -webkit-line-clamp:2; -webkit-box-orient:vertical; overflow:hidden; overflow-wrap:anywhere; }
.info-title-line .summary-chip { flex-shrink:0; max-width:40%; }
.info-identifiers { display:flex; flex-wrap:wrap; gap:3px 8px; font-size:10.5px; margin-top:5px; color:#7c8da3; overflow-wrap:anywhere; }
.info-identifiers .info-system { color:#38659c; background:#edf3fc; border-radius:3px; padding:0 5px; }
.info-reference { font-variant-numeric:tabular-nums; }
.card-info-list .info-meta { color:#7c8da3; font-size:10.5px; margin:5px 0 0; overflow-wrap:anywhere; }
.info-meta > span,.info-description > span { color:#8996a8; margin-right:8px; white-space:nowrap; }
.card-info-list .info-description { margin:5px 0 0; color:#526b89; font-size:11.5px; line-height:1.75; display:-webkit-box; -webkit-line-clamp:2; -webkit-box-orient:vertical; overflow:hidden; overflow-wrap:anywhere; }
.info-card footer { margin-top:auto; }
.todo-card { align-self:start; }
.todo-card footer { margin-top:12px; }
.todo-detail-link { color:#7c8da3; font-size:10.5px; }
.empty-info { align-self:start; padding-bottom:15px; }
.empty-info header { margin-bottom:8px; }
.info-empty { margin:0; }
.empty-indicator { display:inline-block; width:5px; height:5px; border-radius:50%; background:#78a98f; margin:0 8px 2px 0; }
.change-group-summary { display:flex; align-items:center; justify-content:space-between; flex-wrap:wrap; gap:5px 10px; }
.change-group-summary + .change-group-summary { margin-top:7px; }
.automation-summary { display:inline-flex; align-items:baseline; gap:6px; font-size:10.5px; color:#8292a7; }
.automation-summary b { min-width:7ch; color:#45688f; font-size:11px; font-weight:500; font-variant-numeric:tabular-nums; text-align:right; }
.batch-alert-summary{display:flex;flex-wrap:wrap;gap:6px;margin:8px 0}.batch-alert-summary button{padding:4px 7px;border:1px solid #ecd8b6;border-radius:5px;background:#fff8ed;color:#8e6a2d;font-size:11px}.batch-alert-summary button.failed{color:#a74c47;background:#fff3f1;border-color:#ebceca}.batch-alert-summary>span{font-size:11px;color:#8e6a2d;align-self:center}.batch-failure-preview{display:block;text-align:left;max-width:100%;border:0;background:none;color:#935954;font-size:11px;line-height:1.7;overflow-wrap:anywhere;padding:0;margin:0 0 8px}
@media(min-width:651px) {
  .overview-card > .card-summary + footer { margin-top:auto; }
  .overview-card > .card-summary:has(+ footer) { margin-bottom:8px; }
}
.traffic-detail-link{font-size:12px}.traffic-detail-link>span{font-weight:400;color:#8c9eb5}
</style>

<style scoped>
.overview-workbench{display:grid;grid-template-columns:minmax(0,1.1fr) minmax(0,.9fr);gap:20px;align-items:start}
.monitoring-column,.handover-column{min-width:0}.monitoring-column{background:#fff;border:1px solid #dce5f0;border-radius:12px;overflow:hidden;box-shadow:0 3px 10px #27476d04}
.region-heading{display:flex;justify-content:space-between;align-items:center;gap:10px;padding:10px 14px;border-bottom:1px solid #e2e9f3;background:#fff}.region-heading>div{display:flex;align-items:center;gap:10px;min-width:0}.region-heading h2{font-size:17px;letter-spacing:.3px;color:#253e60}.region-heading>span{font-size:11px;color:#8a99ad;white-space:nowrap}.region-icon{display:flex;align-items:center;justify-content:center;padding:7px;border-radius:8px;background:#eaf1fd;color:#4b74b3}.region-icon svg{width:18px;height:18px}.handover-column .region-icon{background:#eaf5f1;color:#458473}
.module-heading-line{display:flex;justify-content:space-between;align-items:center;gap:10px;padding:11px 14px}.module-heading-line h3{font-size:13px}.module-open{display:inline-flex;align-items:center;gap:7px;padding:0;border:0;background:none;color:#345779;font:inherit;font-weight:600;text-align:left}.module-open:hover{color:#285fb9}.module-open svg{width:13px;height:13px;color:#8da6c8}.module-open:hover svg{color:#285fb9}
.switch-summary{display:flex;justify-content:space-between;flex-wrap:wrap;gap:4px 12px;padding:8px 14px;font-size:11px;color:#7386a0;background:#fafbfd}.switch-summary>span{color:#9ca9bb}.source-unavailable{padding:20px 14px;color:#937437;font-size:13px}
.monitor-summary{display:grid;gap:10px;padding:10px;border-top:1px solid #dce5f0;background:#f4f7fb}.monitor-table-heading,.monitor-row{display:grid;grid-template-columns:minmax(92px,1fr) minmax(85px,.9fr) minmax(0,2.3fr) 112px;align-items:center;gap:12px;padding:8px 14px}.monitor-table-heading{background:#edf2f9;color:#73849e;padding-top:8px;padding-bottom:8px;font-size:11px}.monitor-table-heading>span:last-child{text-align:right}.monitor-row{border:1px solid #dce5f0;border-radius:8px;background:#fff;padding:10px 12px}.monitor-row h3{align-self:stretch;justify-content:center;margin:-10px 0 -10px -12px;padding:10px 12px;border-right:1px solid #d2deee;border-radius:7px 0 0 7px;background:#e5edf8}.monitor-row h3{font-size:13px}.monitor-value{display:flex;flex-direction:column;align-items:flex-start;gap:2px}.monitor-value strong{font-size:23px;color:#365e94;line-height:1.25;font-variant-numeric:tabular-nums}.attention .monitor-value strong{color:#b84754}.monitor-value>span{font-size:11px;color:#8390a3}.monitor-facts{font-size:11px;min-width:0;color:#657b96;overflow-wrap:anywhere}.monitor-facts b{font-variant-numeric:tabular-nums}.monitor-context{font-size:11px;color:#8898ad;margin-top:4px}.monitor-normal{color:#47836a;font-size:11px}.monitor-actions{display:flex;flex-direction:column;align-items:flex-end;gap:5px}.detail-action{display:inline-flex;align-items:center;gap:4px;border:0;background:none;padding:4px 0;color:#4a6e9f;font-size:11px}.detail-action svg{width:13px;height:13px}.detail-action:hover{color:#245fc3;text-decoration:underline}.reason-action{border:1px solid #d9e3ef;background:#f6f9fd;color:#607995;padding:3px 6px;border-radius:5px;font-size:10px}.reason-action.pending{background:#fff0e9;border-color:#efcec4;color:#af5941}.reason-action:hover{border-color:currentColor}.batch-alert-summary{margin:5px 0 0;gap:4px}.batch-alert-summary button{padding:1px 5px;font-size:10px}.batch-alert-summary>span{font-size:10px}
.handover-column{background:#fff;border:1px solid #dce5f0;border-radius:12px;overflow:hidden;box-shadow:0 3px 10px #27476d04}.handover-column .region-heading{background:#f8fbfc}
.handover-column .overview-card{border:0;border-radius:0;box-shadow:none;padding:13px 16px;transition:background .15s}.handover-column .overview-card+.overview-card{border-top:1px solid #e6edf4}.handover-column .overview-card:hover{background:#f8faff}.handover-column .overview-card header{margin-bottom:8px}.handover-column .overview-card h2{font-size:13px}.handover-column .card-open::after{border-radius:0}.handover-column .overview-card:has(.card-open:focus-visible){outline:2px solid #6392dd;outline-offset:-2px}.handover-column .overview-card footer{margin-top:10px;font-size:11px;padding-top:7px}.handover-column .card-info-list{font-size:12px}.handover-column .info-title-line>strong{font-size:13px}.handover-column .info-identifiers,.handover-column .card-info-list .info-meta{font-size:11px;margin-top:3px}.handover-column .card-info-list .info-description{font-size:12px;margin-top:5px}.handover-column .card-info-list li+li{margin-top:10px}.handover-column .overview-card.empty-info{display:grid;grid-template-columns:auto minmax(0,1fr);align-items:center;gap:14px;padding-top:12px;padding-bottom:12px}.handover-column .empty-info header{margin:0;gap:7px}.handover-column .empty-info .card-summary{text-align:right;font-size:11px;white-space:normal}.handover-column .empty-info footer{grid-column:1/-1;margin:0;padding-top:4px;border:0}.handover-column .card-value strong{font-size:23px}.handover-column .info-empty .empty-indicator{display:none}

.handover-column .overview-card{padding:11px 16px}
.handover-column .overview-card header{margin-bottom:7px}
.card-heading-meta{display:flex;align-items:center;gap:8px;min-width:0}
.card-chevron{width:12px;height:12px;flex:none;color:#93a5bc}
.overview-card:hover .card-chevron{color:#356bc0}
.add-todo{font-size:11px;white-space:nowrap}
.handover-column .info-label{color:#8996a8;margin-right:5px}
.handover-column .rights-system-tags{margin-top:0;gap:5px 8px}
.change-summary-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:6px 20px}
.change-summary-grid .change-group-summary{margin:0;gap:3px 7px;justify-content:flex-start}
.change-summary-grid .automation-summary{font-size:10px;gap:4px}
.change-summary-grid .automation-summary b{min-width:0;text-align:left}
.handover-column .overview-card.empty-info{grid-template-columns:minmax(0,1fr) auto;gap:10px;padding-top:11px;padding-bottom:11px}
.handover-column .empty-info header{justify-content:flex-start;margin:0;min-width:0}
.handover-column .empty-info .card-chevron{display:none}
.handover-column .empty-info .card-summary{margin:0}
@media(max-width:560px){.change-summary-grid{grid-template-columns:minmax(0,1fr)}.handover-column .overview-card.empty-info{grid-template-columns:minmax(0,1fr)}.handover-column .empty-info .card-summary{text-align:left}.handover-column .empty-info header{justify-content:space-between}}

@media(max-width:1100px){.overview-workbench{gap:14px}.monitor-table-heading,.monitor-row{grid-template-columns:92px 80px minmax(0,1fr);gap:8px}.monitor-table-heading>span:last-child{display:none}.monitor-actions{grid-column:1/-1;flex-direction:row;justify-content:flex-end;align-items:center}.region-heading{padding:12px}.region-heading>span{display:none}}
@media(max-width:1000px){.overview-workbench{grid-template-columns:minmax(0,1fr)}.monitor-table-heading,.monitor-row{grid-template-columns:100px 95px minmax(0,1fr) 112px}.monitor-table-heading>span:last-child{display:block}.monitor-actions{grid-column:auto;flex-direction:column;align-items:flex-end}.region-heading>span{display:block}}
@media(max-width:560px){.monitor-table-heading{display:none}.monitor-row{grid-template-columns:1fr 1fr;padding:12px}.monitor-value{justify-content:flex-end}.monitor-facts{grid-column:1/-1}.monitor-actions{grid-column:1/-1;flex-direction:row;justify-content:space-between;align-items:center}.region-heading h2{font-size:16px}.handover-column .overview-card{padding:12px}.handover-column .empty-info .card-summary{font-size:11px}.region-heading>span{font-size:10px}}
@media(prefers-reduced-motion:reduce){.monitor-row,.handover-column .overview-card{transition:none}}
</style>

<style scoped>
.reason-progress-strip{display:flex;align-items:center;gap:10px 14px;flex-wrap:wrap;padding:9px 14px;margin:0 0 12px;border:1px solid #ecdcc1;border-radius:9px;background:#fffcf4;color:#76551d;font-size:12px;line-height:1.5}
.progress-icon{width:17px;height:17px;flex:none}.reason-progress-strip strong{font-variant-numeric:tabular-nums;font-size:13px}.reason-progress-strip progress{width:80px;height:5px;appearance:none;border:0;border-radius:4px;background:#e8e1d2;overflow:hidden}.reason-progress-strip progress::-webkit-progress-bar{background:#e8e1d2}.reason-progress-strip progress::-webkit-progress-value{background:#4e9a79}.reason-progress-strip progress::-moz-progress-bar{background:#4e9a79}
.reason-progress-strip.complete{border-color:#cfe3d8;background:#f4faf6;color:#267653}.reason-progress-links{display:flex;align-items:center;flex-wrap:wrap;gap:5px 14px;margin-left:auto}.reason-progress-links button{display:inline-flex;align-items:center;gap:4px;padding:0;border:0;background:none;color:#885d1b;font-size:12px}.reason-progress-links button:hover{text-decoration:underline}.reason-progress-links svg{width:12px;height:12px}
.region-heading h2{font-size:17px;color:#24374f}.region-heading>span{font-size:12px;color:#68798e}.traffic-detail-link{font-size:13px}.traffic-detail-link>span{color:#68798e}.region-icon{background:#eaf1fb}
.switch-summary{font-size:12px;color:#607187;padding-top:7px;padding-bottom:7px}.switch-summary>span{color:#738197}
.monitor-table-heading{background:transparent;color:#62738b;font-size:12px;padding:0 13px}.monitor-table-heading,.monitor-row{grid-template-columns:112px 88px minmax(0,1fr) 108px;gap:12px}
.monitor-row h3{font-size:14px;display:flex;flex-direction:column;align-items:flex-start;gap:6px}.monitor-row .card-open{color:#304969}.monitor-value strong{font-size:24px}.monitor-value>span{font-size:12px;color:#66758a}.monitor-facts{font-size:12px;color:#52647c}.monitor-context{font-size:12px;color:#66758a}.monitor-normal{font-size:12px}
.monitor-state{display:inline-flex;align-items:center;gap:4px;font-size:11px;line-height:1.5;font-weight:500}.monitor-state svg{width:13px;height:13px}.monitor-state.bad{color:#ae3546}.monitor-state.warning{color:#996213}.monitor-state.ok{color:#267653}.monitor-state.unknown,.monitor-state.error{color:#667085;border-bottom:1px dashed #a5afbc}
.detail-action{font-size:12px;color:#35659f}.reason-action{font-size:11px;padding:3px 7px}.reason-action.pending{color:#a4542f;background:#fff5e7;border-color:#e8c99f}.batch-alert-summary button,.batch-alert-summary>span{font-size:11px}
.summary-chip{font-size:12px;line-height:1.5;border:1px solid transparent}.summary-chip b{font-size:12px}.summary-chip.success{color:#267653;background:#edf7f1}.summary-chip.danger{color:#ac3548;background:#fff0f2;border-color:#f1d0d8}.summary-chip.warning{color:#936118;background:#fff6e5;border-color:#eedbb5}.summary-chip.info{color:#38659c;background:#eef4fc}.summary-note{font-size:12px;color:#66758a}
/* Separate modules without forcing empty and populated modules to the same height. */
.handover-column{border:0;background:transparent;box-shadow:none;overflow:visible}
.handover-column>.region-heading{border:1px solid #dce5f0;border-radius:10px;margin-bottom:10px;background:#f8fbfc}
.handover-modules{display:grid;gap:10px}
.handover-column .overview-card{padding:0;border:1px solid #dce5f0;border-radius:10px;background:#fff;overflow:visible}
.handover-column .overview-card+.overview-card{border-top:1px solid #dce5f0}
.handover-column .overview-card>header{padding:9px 13px;margin:0;border-bottom:1px solid #d2deee;border-radius:9px 9px 0 0;background:#e5edf8;gap:10px}
.handover-module-heading{display:flex;align-items:baseline;gap:9px;min-width:0;flex-wrap:wrap}
.handover-column .overview-card h2{font-size:13px;color:#304969;font-weight:650}
.handover-module-heading .badge{font-size:11px;padding:0;background:transparent;color:#6b7a90;font-weight:400}
.handover-module-heading .badge.error,.handover-module-heading .badge.unknown{color:#8a5d32}
.card-heading-meta{flex:none;gap:10px}.card-chevron{width:13px;height:13px}.add-todo{font-size:11px;color:#35659f}
.handover-column .card-info-list{padding:11px 13px 10px}
.handover-column .card-info-list li{border:0;padding:0}
.info-title-copy{display:flex;gap:7px;align-items:baseline;min-width:0;flex:1}
.info-title-copy>strong{min-width:0;color:#263e5a;font-size:14px;font-weight:600;line-height:1.55;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden;overflow-wrap:anywhere}
.info-system{display:inline-flex;flex:none;max-width:40%;padding:0;color:#58718e;font-size:11px;font-weight:500;line-height:1.6;overflow-wrap:anywhere;background:transparent}
.info-title-line .summary-chip{font-size:11px}
.handover-column .info-identifiers{font-size:11px;color:#6b7b90;gap:3px 10px;margin-top:8px;line-height:1.5}
.handover-column .info-label{color:#6b7b90}
.handover-column .card-info-list .info-description{font-size:12px;line-height:1.65;color:#52667e;margin-top:6px}
.info-description>span{color:#6b7b90;font-size:11px}
.handover-column .overview-card.empty-info{display:flex;flex-direction:row;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:5px 12px;padding:10px 13px}
.handover-column .empty-info>header{background:transparent;padding:0;border:0;margin:0}
.handover-column .empty-info .card-summary{font-size:12px;color:#66768b;margin:0;padding:0}
.handover-column .source-missing{background:#fafbfc}
.handover-column .source-missing>.card-status{margin:10px 13px;padding:8px 10px;border:1px dashed #a8b4c3;border-radius:7px;background:#fff;color:#647085;font-size:12px;line-height:1.6}
.handover-column .rights-system-tags{margin:0;padding:10px 13px;gap:6px 12px}
.rights-system-tags .summary-chip{padding:0;background:transparent;color:#536b89}
.rights-system-tags .summary-chip b{color:#304e74}
.change-summary-grid{padding:10px 13px;gap:7px 18px}
.change-summary-grid .change-group-summary{justify-content:flex-start;gap:5px 10px}
.change-summary-grid .summary-chip{min-width:86px;padding:0;border:0;background:transparent;font-size:12px}
.change-summary-grid .automation-summary{align-items:center;gap:5px;max-width:100%;padding:2px 6px;border:1px solid #e0e8f3;border-radius:5px;background:#f4f7fc;font-size:11px;color:#577ca9;line-height:1.5}
.change-summary-grid .automation-summary svg{width:13px;height:13px;flex:none}
.change-summary-grid .automation-summary b{font-size:12px;overflow-wrap:anywhere}
.change-summary-grid .automation-summary:hover{border-color:#a7bfdf;background:#eaf2fc}
.change-summary-grid .automation-summary:focus-visible{outline:2px solid #3c72bf;outline-offset:2px}
.handover-column .changes-card>.summary-tags{padding:10px 13px}

/* The border animation never covers text or receives pointer input. */
@property --module-glow-angle{syntax:"<angle>";inherits:false;initial-value:0deg}
.module-surface{position:relative}
.module-surface,.handover-column .overview-card.module-surface{transition:transform .18s ease,box-shadow .18s ease,border-color .18s ease}
@supports(mask-composite:exclude){
  .module-surface::before{content:"";position:absolute;inset:-1px;z-index:3;border-radius:inherit;padding:2px;pointer-events:none;opacity:0;background:conic-gradient(from var(--module-glow-angle),transparent 0deg 240deg,#82cbe5 280deg,#3978dd 310deg,transparent 340deg);mask:linear-gradient(#fff 0 0) content-box,linear-gradient(#fff 0 0);mask-composite:exclude}
}
.handover-column .overview-card .card-open::after{border-radius:10px}
.monitor-row .card-open::after{border-radius:8px}
.monitor-row .monitor-actions button,.monitor-row .batch-alert-summary button{position:relative;z-index:1}
.handover-column .overview-card:has(:focus-visible),.monitor-row:has(:focus-visible){outline:2px solid #3c72bf;outline-offset:2px}
.handover-column .overview-card.module-selected,.monitor-row.module-selected{border-color:#477bc6;background:#fff;box-shadow:0 0 0 1px #477bc6,0 0 0 3px #7da8e52e,0 8px 20px #294d8129;transform:translateY(-2px)}
.handover-column .overview-card.module-selected>header,.monitor-row.module-selected>h3{background:#d5e5fc;color:#244f8c}
.handover-column .overview-card.module-selected h2,.monitor-row.module-selected .card-open{color:#244f8c}
.handover-column .overview-card.module-selected.empty-info{background:#edf4ff}
.module-surface.module-selected::after{content:"";position:absolute;left:0;top:9px;bottom:9px;width:3px;border-radius:0 3px 3px 0;background:#477bc6;pointer-events:none;z-index:2}
.module-surface.module-selected::before{animation:module-border-flow 2.4s linear 2}
.traffic-section.module-selected{box-shadow:inset 0 0 0 2px #477bc6}
.monitor-row.module-selected{z-index:1}
@media(hover:hover) and (pointer:fine){
  .handover-column .overview-card:not(.module-selected):hover,.monitor-row:not(.module-selected):hover{background:#fff;border-color:#7298ce;box-shadow:0 8px 20px #294d8129;transform:translateY(-3px)}
  .handover-column .overview-card:not(.module-selected):hover>header,.monitor-row:not(.module-selected):hover>h3{background:#dee9f8}
}
.handover-column .overview-card.module-surface:has(button:active),.monitor-row.module-surface:has(button:active){transform:translateY(0)}
.handover-column .overview-card.module-surface:not(.module-selected):has(button:active),.monitor-row.module-surface:not(.module-selected):has(button:active){box-shadow:0 2px 6px #294d8120}
@keyframes module-border-flow{from{--module-glow-angle:0deg;opacity:1}90%{opacity:1}to{--module-glow-angle:360deg;opacity:0}}
@media(prefers-reduced-motion:reduce){
  .module-surface,.handover-column .overview-card.module-surface{transition:none}
  .module-surface.module-selected::before{animation:none}
  .handover-column .overview-card:not(.module-selected):hover,.handover-column .overview-card.module-selected,.handover-column .overview-card.module-surface:has(button:active),.monitor-row:not(.module-selected):hover,.monitor-row.module-selected,.monitor-row.module-surface:has(button:active){transform:none}
}
@media(max-width:1200px){.monitor-table-heading,.monitor-row{grid-template-columns:100px 75px minmax(0,1fr);gap:8px}.monitor-table-heading>span:last-child{display:none}.monitor-actions{grid-column:1/-1;flex-direction:row;justify-content:flex-end;align-items:center}}
@media(max-width:1000px){.monitor-table-heading,.monitor-row{grid-template-columns:110px 85px minmax(0,1fr) 108px}.monitor-table-heading>span:last-child{display:block}.monitor-actions{grid-column:auto;flex-direction:column;align-items:flex-end}.reason-progress-links{margin-left:0}}
@media(max-width:560px){.reason-progress-strip{gap:7px 10px;padding:9px 12px}.reason-progress-links{width:100%;gap:7px 12px}.reason-progress-strip progress{margin-left:auto;width:60px}.monitor-row{grid-template-columns:1fr 1fr;padding:10px 12px}.monitor-row>h3{margin-bottom:0;border-radius:7px 0 7px 0}.monitor-value{align-items:flex-end}.monitor-facts,.monitor-actions{grid-column:1/-1}.monitor-actions{flex-direction:row;justify-content:space-between;align-items:center}.handover-column .overview-card{padding:0}.handover-column .overview-card.empty-info{padding:10px 12px}.info-title-copy{gap:5px}.info-title-copy>strong{font-size:13px}.info-system{font-size:11px}.handover-column .info-identifiers{font-size:11px}.handover-column .card-info-list .info-description{font-size:12px}.change-summary-grid{grid-template-columns:minmax(0,1fr)}}
.window-tag{font-size:10px;font-weight:400;color:#5c728f;background:#ffffffb5;border:1px solid #d5e0ee;border-radius:4px;padding:1px 5px;line-height:1.4;max-width:100%;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.window-tag-inline{font-size:10.5px;font-weight:400;color:#5f7490;background:#ffffffb8;border:1px solid #d4e0ee;border-radius:4px;padding:0 5px;line-height:1.6}
.retry-module-btn{border:1px solid #d59a4a;background:#fff7e8;color:#91560b;border-radius:5px;padding:2px 7px;font-size:11px;cursor:pointer;position:relative;z-index:2;white-space:nowrap}
.retry-module-btn:hover:not(:disabled){background:#ffedd0}
.urgency-chip{font-size:10px;padding:1px 5px;border-radius:4px;font-weight:600;flex:none;background:#edf3fc;color:#35639c}
.urgency-chip.danger{background:#ffecef;color:#b2273f}
.urgency-chip.warning{background:#fff4df;color:#975b0e}
.ledger-tag{background:#eef4fc;color:#356199;border-radius:4px;padding:0 5px}
.card-more-cue{padding:4px 13px 10px;border-top:1px dashed #e7eef6;text-align:right;font-size:12px}
.change-board-strip{padding:10px 13px 4px;border-bottom:1px dashed #e6edf5}
.bucket-chips{display:flex;flex-wrap:wrap;gap:6px;margin-bottom:8px}
.change-highlights{list-style:none;margin:0;padding:0;display:grid;gap:5px;font-size:11.5px;color:#415b7a}
.change-highlights li{display:flex;align-items:baseline;flex-wrap:wrap;gap:6px;padding:4px 7px;border-radius:5px;background:#f7faff;border-left:3px solid #598ad6}
.change-highlights li.hi-waiting{background:#fffcf4;border-left-color:#d89c3b}
.hi-badge{font-size:10px;padding:1px 5px;border-radius:4px;font-weight:600;background:#e8f1ff;color:#275eb3}
.hi-badge.danger{background:#ffeaee;color:#b5263e}
.hi-badge.warning{background:#fff2d6;color:#8f580e}
.hi-sys{color:#5e7490;font-size:11px}
.hi-step{color:#354d6b;flex:1;min-width:120px}
.hi-pct{margin-left:auto;color:#285ea8;font-variant-numeric:tabular-nums}
.controls-card .controls-body{padding:10px 13px}
.controls-card.controls-overdue{border-color:#ebbac3;background:#fffafb}
.controls-card.controls-overdue>header{background:#fdecef;border-bottom-color:#f2cbd2}
.controls-warn{margin:6px 0 0;font-size:11.5px;color:#ad283f;font-weight:500}
.ai-summary-btn{border:1px solid #b9cef5;background:#eef5ff;color:#2156ad;border-radius:5px;padding:2px 8px;font-size:11px;font-weight:600;cursor:pointer;position:relative;z-index:2;white-space:nowrap}
.ai-summary-btn:hover{background:#dcebff;border-color:#7ca7eb}
.core-systems-mini{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:5px;margin-bottom:8px}
.core-sys-pill{display:grid;gap:2px;padding:5px 7px;border:1px solid #d7e3f1;border-radius:6px;background:#f7faff;text-align:left;cursor:pointer;position:relative;z-index:2;font:inherit}
.core-sys-pill:hover{border-color:#6694d4;background:#edf4ff}
.core-sys-pill.risk{border-left:3px solid #c53048;background:#fff8f9}
.core-sys-pill.idle{background:#fafbfd;border-style:dashed;opacity:.72}
.cs-head{display:flex;justify-content:space-between;align-items:baseline;gap:4px;font-size:11.5px;color:#1e3f6b}
.cs-head em{font-style:normal;font-size:10.5px;color:#3565a8;font-weight:600}
.core-sys-pill.idle .cs-head em{color:#8a99ad;font-weight:400}
.cs-meta{font-size:10px;color:#546c88;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.cs-meta.idle-text{color:#92a0b2}
.impact-quick-strip{display:flex;flex-wrap:wrap;gap:5px;margin-bottom:8px}
.ov-imp{display:inline-flex;align-items:center;gap:3px;padding:2px 7px;border-radius:999px;font-size:10.5px;font-weight:600;border:1px solid transparent;cursor:pointer;position:relative;z-index:2;font-family:inherit}
.ov-imp.org-hq{background:#f5ecff;border-color:#d8bdf2;color:#6c22a6}
.ov-imp.org-nucc{background:#e8f8fb;border-color:#aadde7;color:#0e6678}
.ov-imp.org-cup{background:#ebf3ff;border-color:#b7cef5;color:#1d4fb0}
.ov-imp.db-ddl{background:#fff2e4;border-color:#f3c499;color:#b0490a}
.ov-imp.high-priv{background:#ffecee;border-color:#f1b8c3;color:#b51f3b}
.ov-imp:hover{filter:brightness(.96)}
.cs-impacts{display:flex;flex-wrap:wrap;gap:3px;margin-top:1px}
.dot-tag{font-style:normal;font-size:9.5px;font-weight:600;padding:0 4px;border-radius:3px;line-height:1.45}
.dot-tag.org-hq{background:#f3e7ff;color:#6c22a6}
.dot-tag.org-nucc{background:#e4f7fa;color:#0c6475}
.dot-tag.org-cup{background:#e7f0ff;color:#1b4dad}
.dot-tag.db-ddl{background:#ffefe0;color:#b0490a}
.dot-tag.high-priv{background:#ffe6eb;color:#b51f3b}
</style>
