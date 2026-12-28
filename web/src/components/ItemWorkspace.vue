<script setup>
import {computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch} from 'vue';
import {request} from '../api.js';
import D from '../domain/ops-data.js';
import {shiftOf, titles} from '../domain/handover.js';
import {useBulkSelection} from '../composables/useBulkSelection.js';
import AppModal from './AppModal.vue';
import ChangeDetailsTable from './ChangeDetailsTable.vue';
import ChangeSystemBoard from './ChangeSystemBoard.vue';
import WorkspaceDetail from './WorkspaceDetail.vue';
import {changeTitle, executionMode, durationLabel, automationLabel} from '../domain/changes.js';
import {changeGroupTone, summaryTone} from '../domain/overview.js';

const props = defineProps({
  record:{type:Object, required:true}, busy:Boolean,
  group:{type:String, default:'all'}, mode:{type:String, default:'detail'}, editable:Boolean, moduleReview:Boolean,
  reviewActions:Object,
  initialBucket:{type:String, default:''},
  initialCoreSystem:{type:String, default:''},
  initialImpactFilter:{type:String, default:''},
  autoChangeSummary:Boolean,
});
const emit = defineEmits(['note','bulk','bulk-module','brief','dirty','edit','detail','progress-saved']);
const defaultCheckState = () => props.mode === 'check' && !props.moduleReview ? 'unchecked' : 'all';
const filters = reactive({group:props.mode === 'brief' ? 'todos' : props.group, q:'', system:'', level:'', status:'', checkState:defaultCheckState(), sort:'attention',changeGroup:'',executionMode:'',executionBucket:props.initialBucket||'',coreSystem:props.initialCoreSystem || '',orderCategory:'',impactFilter:props.initialImpactFilter || ''});
const page = ref(1), pageSize = ref(20), result = ref(null), loading = ref(false), error = ref(''), stale = ref(false);
const detail = ref(null), rawExpanded = ref(false), drafts = reactive({});
const workspace = ref(null);
const inlineWidth = ref(0);
let widthObserver, widthRaf;
onMounted(() => {
  if (!workspace.value) return;
  inlineWidth.value = workspace.value.clientWidth;
  widthObserver = new ResizeObserver(([entry]) => {
    if (typeof cancelAnimationFrame === 'function') cancelAnimationFrame(widthRaf);
    if (typeof requestAnimationFrame === 'function') {
      widthRaf = requestAnimationFrame(() => { inlineWidth.value = entry.contentRect.width; });
    } else {
      inlineWidth.value = entry.contentRect.width;
    }
  });
  widthObserver.observe(workspace.value);
});
let sequence = 0, queryTimer, refreshQueued = false, disposed = false;
const specialSources = computed(() => D.supplementalFromRecord(props.record));
function itemSource(key) { return specialSources.value[key] || D.coreSourceState(props.record,key); }
const rows = computed(() => (result.value?.items || []).filter(item => item.manual_id || specialSources.value[item.key] || itemSource(item.key).status==='ok').map(item => ({
  ...item, referencePreview:short(item.reference,34),
  titlePreview:short((item.key==='changes' && changeTitle(item.raw)) || item.title,75),
  detailPreview:short(item.detail,100),
})));
const rawDetail = computed(() => rawExpanded.value && detail.value ? JSON.stringify(detail.value.item.raw, null, 2) : '');
const groups = computed(() => {
  const keys = D.keysForShift(shiftOf(props.record), props.record);
  return [...keys,...Object.keys(specialSources.value).filter(key => props.record.summary?.groups[key])];
});
const unavailableSources = computed(() => (filters.group==='all'?groups.value:[filters.group]).map(key => ({key,...itemSource(key)})).filter(item => item.status!=='ok'));
const total = computed(() => result.value?.total || 0);
const pageCount = computed(() => Math.max(1, Math.ceil(total.value / pageSize.value)));
const isChanges = computed(() => filters.group === 'changes');
const changeGroups = computed(() => result.value?.change_groups || []);
const selectedChangeGroup = computed(() => changeGroups.value.find(group => group.key === filters.changeGroup));
const changeTotals = computed(() => changeGroups.value.reduce((total,group) => ({
  totalCount:total.totalCount+group.totalCount,autoCount:total.autoCount+group.autoCount,
  manualCount:total.manualCount+group.manualCount,unknownModeCount:total.unknownModeCount+group.unknownModeCount,
}), {totalCount:0,autoCount:0,manualCount:0,unknownModeCount:0}));
const changeSummary = computed(() => selectedChangeGroup.value || changeTotals.value);
const changeBoard = computed(() => result.value?.change_board || props.record.change_board || null);
const detailIndex = computed(() => oldDetail.value ? -1 : rows.value.findIndex(item => item.id === detail.value?.item.id));
const selectionScope = computed(() => JSON.stringify([props.record.id,props.record.revision,props.mode,props.group,
  filters.group,filters.q,filters.system,filters.level,filters.status,filters.checkState,filters.sort,filters.changeGroup,filters.executionMode,filters.executionBucket,filters.coreSystem,filters.orderCategory,filters.impactFilter,pageSize.value,page.value]));
const {eligible,selectedIds,uncheckedIds,checkedIds,allSelected,partlySelected,selectRow,selectPage,clearSelection} = useBulkSelection(rows,selectionScope);
const canEdit = computed(() => props.editable && !props.busy && !loading.value && !error.value);
const selectedBrief = computed(() => props.record.brief_item_ids || []);
const changedDrafts = computed(() => Object.entries(drafts).filter(([,draft]) => draft.value !== draft.saved));
const activeDraftKey = computed(() => detail.value ? draftKey(detail.value.item.id, detail.value.revision, detail.value.recordId) : '');
const activeDraft = computed(() => drafts[activeDraftKey.value]);
const oldDetail = computed(() => detail.value && (detail.value.revision !== props.record.revision || detail.value.recordId !== props.record.id));
const reviewReasons = computed(() => new Map((props.moduleReview ? props.record.exception_items || [] : [])
  .filter(item => item.group === props.group)
  .map(item => [item.id, item.reason || '未记录原因'])));
const dirty = computed(() => changedDrafts.value.length > 0);
const moduleBulkReview = ref(null);
const showBoard=ref(false);
const moduleBulkCount = computed(() => {
  const group = props.record.summary?.groups?.[props.group];
  if (!props.moduleReview || props.mode !== 'check' || props.record.phase !== 'PENDING_CONFIRM' ||
      !D.keysForShift(shiftOf(props.record), props.record).includes(props.group) || itemSource(props.group).status !== 'ok' ||
      group?.request_status !== 'ok' || group.total < 2) return 0;
  return Math.max(0, group.total - group.checked);
});
const canBulkModule = computed(() => canEdit.value && !dirty.value && moduleBulkCount.value > 0);
const moduleBulkStale = computed(() => {
  const review = moduleBulkReview.value;
  if (!review) return false;
  return review.id !== props.record.id || review.version !== props.record.version ||
    review.group !== props.group || review.count !== moduleBulkCount.value;
});

function draftKey(id, revision = props.record.revision, recordId = props.record.id) { return recordId + ':' + revision + ':' + id; }
function synchronizeDraft(item, revision, recordId) {
  const key = draftKey(item.id, revision, recordId), saved = item.note || '';
  if (!drafts[key]) drafts[key] = {item, revision, recordId, value:saved, saved};
  else {
    const draft = drafts[key];
    if (draft.value === draft.saved) draft.value = saved;
    draft.saved = saved;
    draft.item = item;
  }
}
function openDetail(item) {
  const revision = props.record.revision, recordId = props.record.id;
  if (props.mode === 'check') synchronizeDraft(item, revision, recordId);
  rawExpanded.value = false;
  detail.value = {item, revision, recordId};
}
function closeDetail() { detail.value = null; }
function toggleDetail(item) {
  if (loading.value || props.busy) return;
  if (!oldDetail.value && detail.value?.item.id === item.id) closeDetail();
  else openDetail(item);
}
function escapeDetail(event) { if (detail.value && !moduleBulkReview.value) { event.preventDefault(); event.stopPropagation(); closeDetail(); } }
function reopenDraft(draft) {
  rawExpanded.value = false;
  detail.value = {item:draft.item, revision:draft.revision, recordId:draft.recordId};
}
function discardDraft(key) { drafts[key].value = drafts[key].saved; }
function saveDraft(key) {
  const draft = drafts[key];
  if (canEdit.value && draft.revision === props.record.revision && draft.recordId === props.record.id && draft.value !== draft.saved) {
    draft.value = draft.value.trim();
    if (draft.value !== draft.saved) emit('note',draft.item.id,draft.value);
  }
}
function toggleBrief(item, event) {
  const checked = event.target.checked;
  event.target.checked = selectedBrief.value.includes(item.id);
  if (canEdit.value && (!checked || selectedBrief.value.length < 5)) emit('brief',item.id,checked);
}
function bulk(checked) {
  const ids = checked ? uncheckedIds.value : checkedIds.value;
  if (canEdit.value && ids.length) emit('bulk',[...ids],checked);
}
function prepareModuleBulk() {
  if (!canBulkModule.value) return;
  const {id,version} = props.record;
  moduleBulkReview.value = {id,version,group:props.group,count:moduleBulkCount.value};
}
function confirmModuleBulk() {
  if (!moduleBulkReview.value || !canBulkModule.value || moduleBulkStale.value) return;
  const {group,count} = moduleBulkReview.value;
  moduleBulkReview.value = null;
  emit('bulk-module',group,count);
}
function short(value, length = 90) { return D.shortText(value, length); }

function refresh() {
  if (disposed || !props.record?.id) return;
  ++sequence;
  loading.value = true;
  error.value = ''; stale.value = false;
  if (refreshQueued) return;
  refreshQueued = true;
  // 模块、筛选、页码和核对版本可能在同一更新批次变化，只读取最终页面一次。
  nextTick(readQueuedPage);
}
function readQueuedPage() {
  // 保存响应先更新记录，busy 随后解除；等模块自动跳转完成再读取最终模块。
  if (disposed || props.busy || !refreshQueued) return;
  refreshQueued = false;
  readPage(sequence);
}
watch(() => props.busy, busy => { if (!busy && refreshQueued) nextTick(readQueuedPage); });
async function readPage(token) {
  clearTimeout(queryTimer);
  const revision = props.record.revision, recordId = props.record.id;
  const params = new URLSearchParams({revision,group:filters.group,page:page.value,page_size:pageSize.value,q:filters.q,system:filters.system,level:filters.level,status:filters.status,check_state:filters.checkState,sort:filters.sort,change_group:filters.changeGroup,execution_mode:filters.executionMode,execution_bucket:filters.executionBucket,core_system:filters.coreSystem,order_category:filters.orderCategory,impact_filter:filters.impactFilter});
  try {
    const data = await request('/handovers/' + encodeURIComponent(recordId) + '/items?' + params);
    if (token !== sequence) return;
    const lastPage = Math.max(1, Math.ceil(data.total / pageSize.value));
    if (page.value > lastPage) { page.value = lastPage; return; }
    result.value = data;
    if (props.mode === 'check') for (const item of data.items) synchronizeDraft(item, revision, recordId);
    if (detail.value?.revision === revision && detail.value?.recordId === recordId) {
      const updated = data.items.find(item => item.id === detail.value.item.id);
      if (updated) detail.value = {item:updated, revision, recordId};
    }
  } catch (failure) {
    if (token === sequence) {
      stale.value = failure.code === 'STALE_REVISION';
      error.value = stale.value ? '交接数据已更新，请刷新页面。' : failure.message;
    }
  } finally { if (token === sequence) loading.value = false; }
}
function retry() { if (stale.value) window.location.reload(); else refresh(); }
function firstPage() { closeDetail(); if (page.value !== 1) page.value = 1; else refresh(); }
function clearFilters() {
  clearSelection();
  filters.q = ''; filters.system = ''; filters.level = ''; filters.status = '';
  filters.changeGroup = ''; filters.executionMode = ''; filters.executionBucket = '';
  filters.coreSystem = ''; filters.orderCategory = ''; filters.impactFilter = '';
  filters.checkState = defaultCheckState(); filters.sort = 'attention';
  firstPage();
}
function handleProgressSaved() {
  refresh();
  emit('progress-saved');
}
function goPage(value) { if (!props.busy && !loading.value && value >= 1 && value <= pageCount.value) { detail.value = null; page.value = value; } }

watch(() => Boolean(detail.value), open => emit('detail',open));
watch(dirty, value => emit('dirty',value), {immediate:true});
watch(() => props.record.notes, notes => {
  if (!notes) return;
  for (const draft of Object.values(drafts)) {
    if (draft.recordId !== props.record.id || draft.revision !== props.record.revision) continue;
    const saved = notes[draft.item.id] || '';
    if (draft.value === draft.saved) draft.value = saved;
    draft.saved = saved;
  }
}, {deep:true});
// 状态、推送回执和正文保存不改变明细；核对/批注仍需由服务端重新筛选和排序。
watch([
  () => props.record.id, () => props.record.revision, () => props.record.snapshot.fetched_at,
  () => JSON.stringify(props.record.checks || {}), () => JSON.stringify(props.record.notes || {}),
], ([id,revision,fetchedAt],previous) => {
  if (previous && (previous[0] !== id || previous[1] !== revision)) {
    result.value = null; detail.value = null;
    // Choosing image highlights creates a presentation revision without recollecting data.
    if (props.mode === 'brief' && previous[0] === id && previous[2] === fetchedAt) refresh();
    else firstPage();
  }
  else refresh();
}, {immediate:true});
watch(() => [props.group,props.mode,props.initialCoreSystem,props.initialImpactFilter,props.initialBucket], () => {
  clearTimeout(queryTimer);
  result.value = null; detail.value = null;
  filters.group = props.mode === 'brief' ? 'todos' : props.group;
  filters.q = ''; filters.system = ''; filters.level = ''; filters.status = ''; filters.sort = 'attention';
  filters.changeGroup = ''; filters.executionMode = ''; filters.executionBucket = props.initialBucket || '';
  filters.coreSystem = props.initialCoreSystem || ''; filters.orderCategory = ''; filters.impactFilter = props.initialImpactFilter || '';
  filters.checkState = defaultCheckState();
  firstPage();
});
watch(() => filters.group, () => { filters.system = ''; filters.level = ''; filters.status = ''; filters.changeGroup = ''; filters.executionMode = ''; filters.executionBucket = ''; filters.coreSystem = ''; filters.orderCategory = ''; filters.impactFilter = ''; });
watch(() => [filters.group,filters.system,filters.level,filters.status,filters.checkState,filters.sort,filters.changeGroup,filters.executionMode,filters.executionBucket,filters.coreSystem,filters.orderCategory,filters.impactFilter,pageSize.value], firstPage);
watch(() => filters.q, () => { clearTimeout(queryTimer); queryTimer = setTimeout(firstPage, 250); });
watch(page, refresh);
onBeforeUnmount(() => { disposed = true; ++sequence; clearTimeout(queryTimer); if (typeof cancelAnimationFrame === 'function') cancelAnimationFrame(widthRaf); widthObserver?.disconnect(); });
defineExpose({refresh});
</script>

<template>
  <section ref="workspace" class="item-workspace" :aria-busy="loading" @keydown.esc="escapeDetail">
    <div class="workspace-list">
    <p v-for="source in unavailableSources" :key="source.key" class="module-state unknown">{{ titles[source.key] }} · {{ D.statusLabel(source.status) }}：{{ source.message }}</p>
    <div v-if="isChanges && changeBoard && !unavailableSources.length && initialBucket" class="ops-bucket-context">
      <span>{{filters.executionBucket==='unfinished'?'未完成变更 · 含未开始、执行中、延期和回滚':filters.executionBucket==='risk_blocked'?'阻塞或延期 · 含步骤失败、回滚及超时': '变更明细'}}</span>
      <button class="ops-link" @click="showBoard=!showBoard">{{showBoard?'收起汇总':'查看系统汇总'}}</button>
    </div>
    <ChangeSystemBoard
      v-if="isChanges && changeBoard && !unavailableSources.length && (!initialBucket || showBoard)"
      :board="changeBoard"
      :record-id="record.id"
      :selected-system="filters.coreSystem"
      :selected-category="filters.orderCategory"
      :selected-impact="filters.impactFilter"
      :busy="busy || loading"
      :auto-summary="autoChangeSummary"
      @select-system="filters.coreSystem=$event"
      @select-category="filters.orderCategory=$event"
      @select-impact="filters.impactFilter=$event"
    />
    <div v-if="isChanges && changeGroups.length && !unavailableSources.length" class="change-overview">
      <div v-if="changeBoard" class="bucket-filter-bar" role="group" aria-label="按执行状态筛选">
        <button type="button" class="bucket-pill" :class="{active:!filters.executionBucket}" @click="filters.executionBucket=''">全部进度 <b>{{ changeBoard.total }}</b></button>
        <button v-if="changeBoard.totals" type="button" class="bucket-pill" :class="{active:filters.executionBucket==='unfinished'}" @click="filters.executionBucket='unfinished'">未完成 <b>{{changeBoard.totals.unfinished_count}}</b></button>
        <button type="button" class="bucket-pill danger" :class="{active:filters.executionBucket==='risk_blocked'}" @click="filters.executionBucket='risk_blocked'">阻塞 / 延期 <b>{{ changeBoard.buckets.risk_blocked || 0 }}</b></button>
        <button type="button" class="bucket-pill info" :class="{active:filters.executionBucket==='in_progress'}" @click="filters.executionBucket='in_progress'">实施中 <b>{{ changeBoard.buckets.in_progress || 0 }}</b></button>
        <button type="button" class="bucket-pill warning" :class="{active:filters.executionBucket==='not_started'}" @click="filters.executionBucket='not_started'">未开始 <b>{{ changeBoard.buckets.not_started || 0 }}</b></button>
        <button type="button" class="bucket-pill success" :class="{active:filters.executionBucket==='finished'}" @click="filters.executionBucket='finished'">已结束 <b>{{ changeBoard.buckets.finished || 0 }}</b></button>
      </div>
      <div class="change-tabs" role="group" aria-label="变更分组">
        <button type="button" :class="{active:!filters.changeGroup}" :aria-pressed="!filters.changeGroup" :disabled="busy || loading" @click="filters.changeGroup=''">全部 <b>{{ changeTotals.totalCount }}</b></button>
        <button v-for="group in changeGroups" :key="group.key" type="button" :class="{active:filters.changeGroup===group.key}" :aria-pressed="filters.changeGroup===group.key" :disabled="busy || loading" @click="filters.changeGroup=group.key"><span class="status-chip" :class="changeGroupTone(group.key)">{{ group.label }} <b>{{ group.totalCount }}</b></span></button>
      </div>
      <p class="change-stats"><strong>{{ selectedChangeGroup?.label || '全部变更' }} {{ changeSummary.totalCount }} 条</strong><span>自动 {{ changeSummary.autoCount }} · 手动 {{ changeSummary.manualCount }}</span><span v-if="changeSummary.unknownModeCount">类型未提供 {{ changeSummary.unknownModeCount }}</span><strong v-if="selectedChangeGroup?.totalCount" class="change-ratio">自动化占比 {{ automationLabel(selectedChangeGroup) }}</strong><small>按本次完整分组统计</small></p>
    </div>
    <form class="workspace-toolbar" @submit.prevent="firstPage">
      <div class="workspace-filter">
        <label v-if="!moduleReview && group==='all'">分类<select v-model="filters.group" :disabled="mode==='brief' || busy"><option value="all">全部分类</option><option v-for="key in groups" :key="key" :value="key">{{ titles[key] }}</option></select></label>
        <label class="workspace-search">搜索<input v-model="filters.q" type="search" :placeholder="isChanges || filters.group==='all' ? '编号、变更标题、系统、摘要或批注' : '编号、系统、摘要或批注'" maxlength="2000" :disabled="busy"></label>
        <label v-if="isChanges">核心系统<select v-model="filters.coreSystem" :disabled="busy"><option value="">全部 9 大系统</option><option v-for="code in changeBoard?.core_system_order || ['PAY','ACT','AUTH','DASP','DPS','LMP','CIMS','BPC','DSI']" :key="code" :value="code">{{ code }}</option><option v-if="changeBoard?.other_systems?.length" value="OTHER">其他系统</option></select></label>
        <label v-if="isChanges">单据分类<select v-model="filters.orderCategory" :disabled="busy"><option value="">全部（变更+发布）</option><option value="change">仅变更</option><option value="release">仅发布</option></select></label>
        <label v-if="isChanges">重点标识<select v-model="filters.impactFilter" :disabled="busy"><option value="">全部工单</option><option value="any_special">⚡ 全部重点高敏</option><option value="key_org">🏛️ 总行/网联/银联</option><option value="head_office">🏛️ 仅涉及总行</option><option value="nucc">🌐 仅涉及网联</option><option value="unionpay">💳 仅涉及银联</option><option value="db_ddl">🗄️ 数据库 / 大表DDL</option><option value="big_table_ddl">🗄️ 仅大表DDL</option><option value="high_privilege">🔑 仅涉及高权申请</option></select></label>
        <label v-else>系统<select v-model="filters.system" :disabled="busy"><option value="">全部系统</option><option v-for="value in result?.facets.systems || []" :key="value">{{ value }}</option></select></label>
        <label>状态<select v-model="filters.status" :disabled="busy"><option value="">全部状态</option><option v-for="value in result?.facets.statuses || []" :key="value">{{ value }}</option></select></label>
        <label v-if="isChanges">执行类型<select v-model="filters.executionMode" :disabled="busy"><option value="">全部类型</option><option value="AUTO">自动</option><option value="MANUAL">手动</option><option value="UNKNOWN">未提供</option></select></label>
        <label v-else-if="filters.group!=='todos'">级别<select v-model="filters.level" :disabled="busy"><option value="">全部级别</option><option v-for="value in result?.facets.levels || []" :key="value">{{ value }}</option></select></label>
        <label v-if="['check','review'].includes(mode)">核对<select v-model="filters.checkState" :disabled="busy"><option value="all">全部</option><option value="unchecked">未核对</option><option value="checked">已核对</option><option value="annotated">有批注</option></select></label>
        <label>排序<select v-model="filters.sort" :disabled="busy"><option value="attention">待关注优先</option><option value="time_desc">时间从新到旧</option><option value="time_asc">时间从旧到新</option></select></label>
        <button type="button" class="text-button" :disabled="busy" @click="clearFilters">重置筛选</button>
      </div>
    </form>
    <div class="workspace-summary"><span>筛选结果 <strong>{{ total }}</strong> 条 / {{ moduleReview?'本模块':'当前分类' }} {{ result?.group_total ?? '—' }} 条</span><span class="muted">{{ moduleReview?'可筛选已核对事项':'V'+record.revision }}</span></div>
    <p v-if="mode==='brief'" class="hint workspace-brief-hint">已选重点 {{ selectedBrief.length }} / 5 条 · 未选择时展示前 5 条。</p>
    <div v-if="mode==='check'" class="workspace-bulk">
      <label><input type="checkbox" :checked="allSelected" :indeterminate="partlySelected" :disabled="!canEdit || !eligible.length" @change="selectPage($event.target.checked)">全选本页</label>
      <span class="workspace-selection-count" role="status">已选 <strong>{{ selectedIds.length }}</strong> 项 · 已核对 {{ checkedIds.length }} / 未核对 {{ uncheckedIds.length }}</span>
      <Teleport :to="reviewActions" :disabled="!reviewActions">
        <button type="button" class="button small review-undo" :disabled="!canEdit || !checkedIds.length" @click="bulk(false)">取消核对（{{ checkedIds.length }}）</button>
        <button type="button" class="button small review-confirm" :disabled="!canEdit || !uncheckedIds.length" @click="bulk(true)">核对所选（{{ uncheckedIds.length }}）</button>
        <button v-if="moduleBulkCount" type="button" class="button small review-confirm" :disabled="!canBulkModule" @click="prepareModuleBulk">核对本模块（{{ moduleBulkCount }}）</button>
      </Teleport>
      <button class="text-button" :disabled="!canEdit || !selectedIds.length" @click="clearSelection">清空选择</button>
    </div>
    <div v-if="changedDrafts.length" class="workspace-drafts hint">
      <strong>{{ changedDrafts.length }} 条批注尚未保存。</strong>
      <div v-for="[key,draft] in changedDrafts" :key="key"><span>{{ short(draft.item.title,45) }}</span><button class="text-button" @click="reopenDraft(draft)">继续编辑</button><button class="text-button" :disabled="busy" @click="discardDraft(key)">丢弃草稿</button></div>
    </div>
    <div v-if="detail && (error || detailIndex<0)" class="workspace-detached-detail"><WorkspaceDetail :record="record" :item="detail.item" :mode="mode" :editable="editable" :busy="busy || loading" :can-edit="canEdit"
          :old-detail="Boolean(oldDetail)" :raw-expanded="rawExpanded" :raw-detail="rawDetail" :active-draft="activeDraft"
          :reason="!oldDetail ? reviewReasons.get(detail.item.id) : ''"
          @raw="rawExpanded=$event" @draft="activeDraft.value=$event" @save="saveDraft(activeDraftKey)" @discard="discardDraft(activeDraftKey)" @edit="emit('edit',$event)" @progress-saved="handleProgressSaved" /><button class="text-button" @click="closeDetail">收起批注详情</button></div>
    <p v-if="error" class="workspace-error" role="alert">{{ error }} <button class="text-button" :disabled="loading" @click="retry">{{ stale?'刷新页面':'重试' }}</button></p>
    <p v-if="loading" class="workspace-loading" role="status">正在读取明细…</p>
    <div v-if="!error" class="workspace-grid">
      <ChangeDetailsTable v-if="isChanges" :rows="rows" :selected-id="detail?.item.id" :mode="mode" :can-edit="canEdit" :selected-ids="selectedIds"
        :empty-text="loading?'正在读取明细…':unavailableSources.length?'数据来源待核实，不能按无记录或正常处理。':'没有符合当前筛选条件的记录。'" @open="toggleDetail" @select="selectRow"><template #detail><WorkspaceDetail :record="record" :item="detail.item" :mode="mode" :editable="editable" :busy="busy || loading" :can-edit="canEdit"
          :old-detail="Boolean(oldDetail)" :raw-expanded="rawExpanded" :raw-detail="rawDetail" :active-draft="activeDraft"
          :reason="!oldDetail ? reviewReasons.get(detail.item.id) : ''"
          @raw="rawExpanded=$event" @draft="activeDraft.value=$event" @save="saveDraft(activeDraftKey)" @discard="discardDraft(activeDraftKey)" @edit="emit('edit',$event)" @progress-saved="handleProgressSaved" /></template></ChangeDetailsTable>
      <div v-else class="workspace-table-wrap">
        <table class="workspace-table" :class="{'with-reasons':reviewReasons.size}">
          <colgroup>
            <col v-if="mode==='review'" style="width:80px">
            <template v-if="mode==='check'"><col style="width:64px"><col style="width:96px"></template>
            <col v-if="mode==='brief'" style="width:64px">
            <col style="width:160px"><col style="width:110px"><col style="width:100px"><col><col v-if="reviewReasons.size"><col style="width:118px"><col :style="{width:moduleReview?'76px':'60px'}">
          </colgroup>
          <thead><tr><th v-if="mode==='review'">核对结果</th><th v-if="mode==='check'">选择</th><th v-if="mode==='check'">核对状态</th><th v-if="mode==='brief'">图片重点</th><th>编号 / 分类</th><th>系统</th><th>状态 / 级别</th><th>摘要</th><th v-if="reviewReasons.size" class="workspace-reason">异常原因</th><th>时间</th><th>详情</th></tr></thead>
          <tbody>
            <template v-for="item in rows" :key="item.id"><tr :class="{checked:item.checked,abnormal:item.bad,active:detail?.item.id===item.id}" @click="toggleDetail(item)">
              <td v-if="mode==='review'"><span class="status-chip" :class="item.checked?'success':'warning'">{{ item.checked?'已核对':'未核对' }}</span></td>
              <td v-if="mode==='check'" @click.stop><input type="checkbox" :aria-label="'选择事项 '+item.reference" :checked="selectedIds.includes(item.id)" :disabled="!canEdit" @change="selectRow(item.id,$event.target.checked)"></td>
              <td v-if="mode==='check'"><span class="status-chip" :class="item.checked?'success':'warning'">{{ item.checked?'已核对':'待核对' }}</span></td>
              <td v-if="mode==='brief'" @click.stop><span v-if="item.id==='todos-empty'">—</span><input v-else type="checkbox" :aria-label="'选为图片重点 '+item.reference" :checked="selectedBrief.includes(item.id)" :disabled="!canEdit || (!selectedBrief.includes(item.id) && selectedBrief.length>=5)" @change="toggleBrief(item,$event)"></td>
              <td class="workspace-reference"><strong>{{ item.referencePreview }}</strong><small>{{ titles[item.key] }}</small></td>
              <td>{{ item.system }}</td><td><span class="status-chip" :class="summaryTone(item.status)">{{ item.status }}</span><small v-if="item.level && item.level!=='未提供'"><span class="status-chip" :class="summaryTone(item.level)">{{ item.level }}</span></small></td>
              <td class="workspace-title"><span>{{ item.titlePreview }}</span>
                <small v-if="item.key==='changes'"><span class="execution-badge" :class="executionMode(item.raw?.mode).tone">{{ executionMode(item.raw?.mode).label }}</span> · 预计 {{ durationLabel(item.raw?.total_cost) }}</small>
                <small v-else-if="!moduleReview">{{ item.detailPreview }}</small><span v-if="item.note?.trim()" class="workspace-note-marker">有批注</span>
              </td>
              <td v-if="reviewReasons.size" class="workspace-reason"><span>{{ reviewReasons.get(item.id) || '—' }}</span></td>
              <td class="workspace-time">{{ item.time || '未提供' }}</td>
              <td><button class="text-button" :data-detail-id="item.id" :aria-label="(detail?.item.id===item.id ? '收起详情 ' : '查看详情 ')+item.reference" :aria-expanded="detail?.item.id===item.id" @click.stop="toggleDetail(item)">{{ detail?.item.id===item.id?'收起':'展开' }}</button></td>
            </tr>
            <tr v-if="detail?.item.id===item.id && !oldDetail" class="workspace-expanded-row"><td :colspan="(mode==='check'?8:['brief','review'].includes(mode)?7:6)+(reviewReasons.size?1:0)"><div class="workspace-inline-detail" :style="{width:inlineWidth ? Math.max(0,inlineWidth-42)+'px' : '100%'}"><WorkspaceDetail :record="record" :item="detail.item" :mode="mode" :editable="editable" :busy="busy || loading" :can-edit="canEdit"
          :old-detail="Boolean(oldDetail)" :raw-expanded="rawExpanded" :raw-detail="rawDetail" :active-draft="activeDraft"
          :reason="!oldDetail ? reviewReasons.get(detail.item.id) : ''"
          @raw="rawExpanded=$event" @draft="activeDraft.value=$event" @save="saveDraft(activeDraftKey)" @discard="discardDraft(activeDraftKey)" @edit="emit('edit',$event)" @progress-saved="handleProgressSaved" /></div></td></tr>
            </template>
            <tr v-if="!rows.length && !loading"><td :colspan="(mode==='check'?8:['brief','review'].includes(mode)?7:6)+(reviewReasons.size?1:0)" class="workspace-empty">{{ unavailableSources.length?'数据来源待核实，不能按无记录或正常处理。':'没有符合当前筛选条件的记录。' }}</td></tr>
          </tbody>
        </table>
      </div>

    </div>
    <nav class="workspace-pagination" aria-label="明细分页">
      <label>每页 <select v-model.number="pageSize" :disabled="busy || loading"><option :value="20">20 条</option><option :value="50">50 条</option><option :value="100">100 条</option></select></label>
      <span>第 {{ page }} / {{ pageCount }} 页 · {{ total ? (page-1)*pageSize+1 : 0 }}—{{ Math.min(page*pageSize,total) }} / {{ total }} 条</span>
      <button class="button ghost" :disabled="busy || loading || page<=1" @click="goPage(page-1)">上一页</button><button class="button ghost" :disabled="busy || loading || page>=pageCount" @click="goPage(page+1)">下一页</button>
    </nav>
    </div>
    <AppModal v-if="moduleBulkReview" title="确认批量核对" @close="moduleBulkReview=null">
      <p>将核对「{{ titles[moduleBulkReview.group] }}」的全部 {{ moduleBulkReview.count }} 项未核对记录，包括其他页和被筛选隐藏的记录。</p>
      <p>请确认已查看本模块的异常和待跟进事项。</p>
      <p v-if="moduleBulkStale" class="hint" role="status">核对进度已变化，请关闭窗口后重新查看范围。</p>
      <template #footer>
        <button type="button" class="button ghost" autofocus @click="moduleBulkReview=null">取消</button>
        <button type="button" class="button review-confirm" :disabled="!canBulkModule || moduleBulkStale" @click="confirmModuleBulk">确认核对 {{ moduleBulkReview.count }} 项</button>
      </template>
    </AppModal>
  </section>
</template>

<style scoped>
.item-workspace .workspace-table .workspace-expanded-row > td { padding:16px 20px; background:#fafcff; border-bottom:1px solid #d9e3ef; }
.workspace-inline-detail { position:sticky; left:20px; max-width:100%; }
.workspace-detached-detail { padding:16px; border:1px solid #d9e3ef; border-radius:8px; margin-bottom:12px; }
.change-overview { margin-bottom:22px; }
.change-tabs { display:flex; flex-wrap:wrap; border-bottom:1px solid #dfe6ef; gap:4px 12px; }
.change-tabs button { background:transparent; border:0; border-bottom:3px solid transparent; border-radius:0; padding:12px 10px; color:#65788f; font-size:14px; }
.change-tabs button.active { color:#285b9b; border-bottom-color:#3c6fae; font-weight:650; }
.change-tabs b { margin-left:7px; font-size:12px; }
.change-stats { display:flex; flex-wrap:wrap; align-items:center; gap:10px 20px; margin:16px 0 0; font-size:13px; color:#627792; }
.change-stats > strong { color:#2f486a; }
.change-stats .change-ratio { color:#356591; }
.change-stats small { font-size:11px; margin-left:auto; }
.item-workspace .workspace-filter label { font-size:12px; gap:7px; white-space:nowrap; }
.bucket-filter-bar { display:flex; flex-wrap:wrap; gap:8px; margin-bottom:12px; }
.bucket-pill { border:1px solid #d4dfed; background:#f7faff; color:#455e7d; border-radius:999px; padding:5px 12px; font-size:12px; cursor:pointer; display:inline-flex; align-items:center; gap:6px; }
.bucket-pill b { font-variant-numeric:tabular-nums; }
.bucket-pill.active { background:#2a62bc; border-color:#2a62bc; color:#fff; font-weight:600; }
.bucket-pill.danger:not(.active) { border-color:#f0c1c9; background:#fff4f6; color:#ad2740; }
.bucket-pill.info:not(.active) { border-color:#bed6f5; background:#eef5ff; color:#275eb3; }
.bucket-pill.warning:not(.active) { border-color:#ecd4a3; background:#fffaf0; color:#965d11; }
.bucket-pill.success:not(.active) { border-color:#bfe2ce; background:#eff9f3; color:#1f774d; }
.item-workspace .workspace-filter input,.item-workspace .workspace-filter select { font-size:13px; padding:9px 10px; }
.item-workspace .workspace-table { font-size:13px; }
.item-workspace .workspace-table th { font-size:12px; }
.item-workspace .workspace-table th,.item-workspace .workspace-table td { padding:13px 12px; }
.item-workspace .workspace-table small,.item-workspace .workspace-table .workspace-time { font-size:12px; }
.item-workspace .workspace-reference strong { font-size:13px; }
.workspace-table.with-reasons { min-width:1020px; }
.workspace-table .workspace-reason { border-inline-start:1px solid #d9e2ee; }
.workspace-reason span { display:-webkit-box; -webkit-line-clamp:3; -webkit-box-orient:vertical; overflow:hidden; min-width:115px; max-width:320px; white-space:pre-line; overflow-wrap:anywhere; font-size:12px; line-height:1.6; }
@media(max-width:750px) {
  .workspace-table .workspace-expanded-row > td { padding:12px; }
  .change-stats small { margin-left:0; width:100%; }
}
</style>
