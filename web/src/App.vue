<script setup>
import {computed, defineAsyncComponent, nextTick, onMounted, onBeforeUnmount, ref, watch} from 'vue';
import {useHandover} from './composables/useHandover.js';
import {apiUrl, request} from './api.js';
import {deliveryLabel, receiptStatus} from './domain/delivery.js';
import D from './domain/ops-data.js';
import {titles, timeText} from './domain/handover.js';
import AppModal from './components/AppModal.vue';
import OpsShell from './components/OpsShell.vue';
import ShiftHeader from './components/ShiftHeader.vue';
import ShiftDashboard from './components/ShiftDashboard.vue';
import ItemWorkspace from './components/ItemWorkspace.vue';
import ActivityHistory from './components/ActivityHistory.vue';
import ManualTodoForm from './components/ManualTodoForm.vue';
import PushSettings from './components/PushSettings.vue';
import ReminderSettings from './components/ReminderSettings.vue';
import NoticeEditor from './components/NoticeEditor.vue';
import HandoverInfoDetails from './components/HandoverInfoDetails.vue';
import {infoTitles} from './domain/handover-info.js';
import {summaryTone} from './domain/overview.js';
import SupplementalDetails from './components/SupplementalDetails.vue';
import CollectionSettings from './components/CollectionSettings.vue';
import RetentionSettings from './components/RetentionSettings.vue';
import CollectionNotice from './components/CollectionNotice.vue';
import CollectionGapForm from './components/CollectionGapForm.vue';
import ExceptionReasons from './components/ExceptionReasons.vue';
import AiAssistant from './components/AiAssistant.vue';
import SystemSelfCheck from './components/SystemSelfCheck.vue';

const OverviewCards=defineAsyncComponent(()=>import('./components/OverviewCards.vue'));
const IssueLedgerView=defineAsyncComponent(()=>import('./components/IssueLedgerView.vue'));
const AnalyticsView=defineAsyncComponent(()=>import('./components/AnalyticsView.vue'));
const OperationalControlsView=defineAsyncComponent(()=>import('./components/OperationalControlsView.vue'));
const HistoryView=defineAsyncComponent(()=>import('./components/HistoryView.vue'));
const AiSettings=defineAsyncComponent(()=>import('./components/AiSettings.vue'));
const ReportView=defineAsyncComponent(()=>import('./components/ReportView.vue'));
const ConfirmationView=defineAsyncComponent(()=>import('./components/ConfirmationView.vue'));

const settingsSection=ref('diagnostics');
const settingsSections=[['diagnostics','系统自检'],['ai','AI 助手'],['collection','自动采集'],['retention','数据保留'],['push','群消息推送'],['reminders','未确认提醒']];
function showSettings(key){if(leaveChecks()){settingsSection.value=key;error.value='';}}
const store=useHandover();
const {record,options,history,historyTrash,historyStale,historyReview,busy,error,info,day,handover,failureMode,model,shift,editable,gapSources,blockingFailures,missingReasons,handoverBlock,canSubmit,context,page,isHistory,pushSettings,reminderSettings,collectionSettings,retentionSettings,demoEnabled}=store;
const drawer=ref(null), editingTodo=ref(null), nextScenario=ref(null);
const changeFocusBucket=ref(''),changeFocusSystem=ref(''), changeFocusImpact=ref(''), changeAutoSummary=ref(false);
const workspaceDetailOpen = ref(false);
watch(drawer, value => {
  workspaceDetailOpen.value=false;
  if (value !== 'changes') { changeFocusBucket.value='';changeFocusSystem.value=''; changeFocusImpact.value=''; changeAutoSummary.value=false; }
});
function openChangeSystem(code) { changeFocusSystem.value = code || ''; changeFocusImpact.value = ''; changeAutoSummary.value = false; drawer.value = 'changes'; }
function openChangeImpact(impact) { changeFocusSystem.value = ''; changeFocusImpact.value = impact || ''; changeAutoSummary.value = false; drawer.value = 'changes'; }
function openChangeSummary() { changeFocusSystem.value = ''; changeFocusImpact.value = ''; changeAutoSummary.value = true; drawer.value = 'changes'; }
const dirtyChecks=ref(false), dirtyGroupSettings=ref(false), dirtyReminderSettings=ref(false), dirtyNotice=ref(false), image=ref(''), imageLoading=ref(false), imageError=ref('');
const dirtyCollectionSettings=ref(false), dirtyRetentionSettings=ref(false), dirtyAiSettings=ref(false), pendingCollection=ref(null), collectionNotice=ref(null);
const dirtySettings=computed(()=>dirtyGroupSettings.value || dirtyReminderSettings.value || dirtyCollectionSettings.value || dirtyRetentionSettings.value || dirtyAiSettings.value);
const dirtyReasons = ref(false), dirtyGaps = ref(false);
const dirtyTodo = ref(false), todoVersion = ref(null);
const todoStale = computed(() => drawer.value==='todo' && record.value?.version!==todoVersion.value);
const shiftDiff = ref(null), diffExpanded = ref(false), diffLoading = ref(false), diffError = ref('');
let diffSequence=0;
const briefingData = ref(null), briefingLoading = ref(false), briefingCopied = ref('');
const resolveNote = ref('');
let imageSequence=0;
watch(() => record.value?.id + ':' + record.value?.revision, () => {
  diffSequence++;
  diffError.value='';
  diffLoading.value=false;
  shiftDiff.value = null;
  diffExpanded.value = false;
});
async function toggleShiftDiff() {
  if (diffExpanded.value) { diffExpanded.value = false; return; }
  diffExpanded.value = true;
  if (shiftDiff.value || diffLoading.value || !record.value?.id) return;
  const seq=++diffSequence;
  diffLoading.value=true;
  diffError.value='';
  try {
    const data=await store.loadDiff();
    if(seq===diffSequence)shiftDiff.value=data;
  } catch(err) {
    if(seq===diffSequence)diffError.value=err.message||'暂时无法获取跨班对比，请重试。';
  } finally { if(seq===diffSequence)diffLoading.value=false; }
}
async function openBriefing() {
  if (!record.value?.id || busy.value) return;
  drawer.value = 'briefing';
  briefingData.value = null;
  briefingLoading.value = true;
  briefingCopied.value = '';
  try { briefingData.value = await store.loadBriefing(); }
  catch (err) { error.value = err.message || '口播摘要生成失败'; }
  finally { briefingLoading.value = false; }
}
async function copyBriefing(text, label) {
  try {
    await navigator.clipboard.writeText(text || '');
    briefingCopied.value = label + '已复制到剪贴板';
    setTimeout(() => { briefingCopied.value = ''; }, 2500);
  } catch {
    error.value = '浏览器未授予剪贴板权限，请手动全选复制。';
  }
}
async function handleReject(category, reason) {
  if (await store.reject(category, reason)) {
    page.value = 'work';
    drawer.value = 'notice';
  }
}
async function handleResolveDelivery(kind, resolution) {
  const task = record.value?.deliveries?.[kind];
  if (!task?.task_id || !resolveNote.value.trim()) return;
  if (await store.resolveDelivery(kind, task.task_id, resolution, resolveNote.value.trim())) {
    resolveNote.value = '';
  }
}
const pendingReasonGroups=computed(() => {
  const counts = new Map();
  for (const item of missingReasons.value) {
    counts.set(item.group, (counts.get(item.group) || 0) + 1);
  }
  return Array.from(counts, ([key,count]) => ({key, count, label:titles[key]}));
});
const reasonGroup=ref('');
function openReasons(group) { reasonGroup.value=group;drawer.value=group==='batch'?'batch':'reasons'; }
function openCollectionGaps() { error.value='';drawer.value='collection-gaps'; }
async function saveCollectionGaps(notes, version) {
  if (await store.saveCollectionExceptions(notes, version)) drawer.value=null;
}
const collectionGapLabels = computed(() => (record.value?.collection_gaps || []).map(item => item.label).join('、'));
const earlyPreview=ref(false), maintenanceNotice=ref('');
async function previewOnly(kind) {
  if(busy.value || !leaveChecks() || !await store.refreshMaintenance())return;
  maintenanceNotice.value=info.value;
  earlyPreview.value=true;drawer.value=kind;
}
watch(drawer, value => {
  if (!['brief','notice'].includes(value)) earlyPreview.value=false;
  if (!['brief','notice','resubmit'].includes(value)) maintenanceNotice.value='';
});
async function loadBriefPreview(retry=false) {
  const sequence=++imageSequence;
  if(drawer.value!=='brief' || !record.value){imageLoading.value=false;return;}
  const id=record.value.id,revision=record.value.revision;
  image.value='';imageLoading.value=true;imageError.value='';
  try {
    const value=record.value.deliveries.brief
      ? apiUrl('/handovers/'+id+'/image?revision='+revision+(retry?'&retry='+sequence:'')) : await store.briefImage();
    if(sequence===imageSequence && record.value?.id===id && record.value.revision===revision) image.value=value;
  } catch(failure) { if(sequence===imageSequence)imageError.value=failure.message; }
  finally { if(sequence===imageSequence && !image.value)imageLoading.value=false; }
}
function imageLoaded(event) {
  if(event.currentTarget.getAttribute('src')===image.value)imageLoading.value=false;
}
function imageFailed(event) {
  if(event.currentTarget.getAttribute('src')!==image.value)return;
  image.value='';imageLoading.value=false;imageError.value='图片读取失败，请重试。';
}
watch([drawer,()=>record.value?.id,()=>record.value?.revision,()=>!!record.value?.deliveries.brief],()=>{
  loadBriefPreview();
});
function leaveChecks() {
  if (dirtyTodo.value) {
    error.value='补充待办尚未保存，请先保存或放弃修改后离开。';
    return false;
  }
  if (dirtyReasons.value) {
    error.value='异常原因尚未保存，请先保存或取消修改。';
    return false;
  }
  if (dirtyGaps.value) {
    error.value='采集异常说明尚未保存，请先保存或取消修改。';
    return false;
  }
  if(!dirtyChecks.value && !dirtySettings.value && !dirtyNotice.value)return true;
  error.value=dirtyNotice.value?'消息正文尚未保存，请先保存或放弃修改后离开。':dirtySettings.value?'设置尚未保存，请先保存或恢复已保存值后离开。':'有未保存批注，请先保存或丢弃草稿后离开。';return false;
}
function beforeUnload(event) { if(dirtyChecks.value || dirtySettings.value || dirtyNotice.value || dirtyReasons.value || dirtyGaps.value || dirtyTodo.value) { event.preventDefault();event.returnValue=''; } }
function closeDrawer() { if(!busy.value && !dirtyNotice.value && !dirtyReasons.value && !dirtyGaps.value && !dirtyTodo.value)drawer.value=null; }
function previewTab(value) { if(!busy.value && !dirtyNotice.value)drawer.value=value; }
window.addEventListener('beforeunload',beforeUnload);
async function hashChanged() {
  if(busy.value || !leaveChecks()){store.restoreRoute();return;}
  if(await store.initialize())drawer.value=null;
  else store.restoreRoute();
}
window.addEventListener('hashchange',hashChanged);
onBeforeUnmount(()=>{imageSequence+=1;window.removeEventListener('beforeunload',beforeUnload);window.removeEventListener('hashchange',hashChanged);});
async function selectBrief(id,selected) {
  const ids=selected?[...record.value.brief_item_ids,id]:record.value.brief_item_ids.filter(value=>value!==id);
  if(ids.length>5){error.value='简报重点最多选择 5 条。';return;}
  await store.saveDraft({brief_item_ids:ids});
}
async function navigate(action) { if(!busy.value && leaveChecks() && await action())drawer.value=null; }
function demo() { return navigate(()=>store.create('demo30')); }
function enterCurrent() { return navigate(()=>store.enterCurrent()); }
const channelText=computed(() => ({simulated:'模拟推送，未发送企业微信。','wecom-unconfigured':'推送尚未配置。',wecom:'企业微信推送已启用。'}[record.value?.push_mode] || '正在读取推送配置…'));
const handoverStage = computed(() => !isHistory.value && ['DRAFT','READY','REJECTED'].includes(record.value?.phase));
const jointPreview = computed(() => !isHistory.value && ['DRAFT','READY'].includes(record.value?.phase));
const stageNotice = computed(() => !isHistory.value && ['REJECTED','CONFIRMED','CONFIRMED_WITH_NOTE'].includes(record.value?.phase));
const primaryLabel = computed(() => {
  if (isHistory.value) return '查看核对结果';
  if (busy.value) return '处理中…';
  const labels = {READY:'继续预览并交班',PENDING_CONFIRM:'进入接班核对',REJECTED:'准备重新交班',CONFIRMED:'查看交接结果',CONFIRMED_WITH_NOTE:'查看交接结果'};
  return labels[record.value?.phase] || '预览并发起交班';
});
const previewGroup = computed(() => {
  if (!record.value) return '未配置';
  const {brief,notice} = record.value.deliveries;
  const task = jointPreview.value && record.value.phase==='READY' ? (notice || brief) : record.value.deliveries[drawer.value];
  return task ? (task.group_id || '旧任务未记录') : (options.value?.push_group || '未配置');
});
const canSendPreview = computed(() => {
  if (earlyPreview.value || !record.value || busy.value || dirtyNotice.value || blockingFailures.value.length) return false;
  if (jointPreview.value) {
    if (drawer.value==='brief' && (imageLoading.value || imageError.value)) return false;
    return canSubmit.value;
  }
  return drawer.value==='notice' && stageNotice.value && !['success','sending','unknown'].includes(record.value.deliveries.notice?.status);
});
const sendLabel = computed(() => {
  if (busy.value) return '处理中…';
  if (jointPreview.value) {
    if (record.value.phase==='READY' && record.value.deliveries.brief?.status==='success') return '继续发送交接信息';
    return '确认推送图片和文字';
  }
  return record.value?.phase==='REJECTED' ? '推送退回通知' : '推送闭环通知';
});
const briefTodoCount=computed(() => D.coreSourceState(record.value,'todos').status==='ok' ? (record.value?.summary.groups.todos.record_total ?? null) : null);
const modalTitle=computed(() => earlyPreview.value && ['brief','notice'].includes(drawer.value) ? '交接预览' : jointPreview.value && ['brief','notice'].includes(drawer.value) ? '交班预览 · 图片与文字' : titles[drawer.value] || {brief:'图片简报预览',notice:'推送消息预览',briefing:'30 秒极速口播摘要',online:'交易流量监控',batch:'批次监控',todo:editingTodo.value?'编辑补充事项':'补充待办事项',resubmit:'准备重新交班',recollect:'重新采集数据',collection:'更新交接数据','collection-gaps':'采集异常说明',report:'完整交接报表',reasons:titles[reasonGroup.value]+' · 异常原因',about:'数据来源与推送回执',preflight:'交班前检查',silences:'告警屏蔽 · 历史快照'}[drawer.value]);
watch(info, (message, _, onCleanup) => {
  if (!message) return;
  const timer = setTimeout(() => { info.value = ''; }, 2500);
  onCleanup(() => clearTimeout(timer));
});
const pushToast = ref(null);
let toastTimer;
function dismissToast() { clearTimeout(toastTimer); pushToast.value=null; }
function showPushSuccess(subject) {
  dismissToast();
  const simulated = receiptStatus(record.value.deliveries.notice) === 'simulated';
  pushToast.value = {title:simulated?'模拟推送成功':'推送成功',
    text:subject+(simulated?'已完成模拟发送，未发送到企业微信。':'已获得推送网关的成功回执。')};
  toastTimer = setTimeout(dismissToast,8000);
}
watch(() => record.value?.id, dismissToast);
watch(drawer, value => { if (value) dismissToast(); });
onBeforeUnmount(dismissToast);
async function primary() {
  if(busy.value || !leaveChecks())return;
  if(isHistory.value || ['PENDING_CONFIRM','CONFIRMED','CONFIRMED_WITH_NOTE'].includes(record.value.phase)) {page.value='check';return;}
  if(!await store.refreshMaintenance())return;
  maintenanceNotice.value=info.value;
  drawer.value=record.value.phase==='REJECTED'?'resubmit':'notice';
}
async function prepareResubmit() {
  if(await store.prepareSubmit())drawer.value='notice';
}
async function sendPreview() {
  if (!canSendPreview.value) return;
  const joint=jointPreview.value;
  const subject=joint?'图片简报和交接通知':record.value.phase==='REJECTED'?'退回通知':'闭环通知';
  if (!(joint ? await store.submit() : await store.push('notice'))) return;
  drawer.value=null;
  if (joint) page.value='check';
  showPushSuccess(subject);
}
function tab(value) {
  if(value==='history')return navigate(store.loadHistory);
  if(value==='settings')return navigate(store.loadPushSettings);
  if(['issues','controls','analytics'].includes(value))return navigate(()=>store.loadStandalonePage(value));
  if(leaveChecks())store.setPage(value);
}
function direction(value) { if(value!==handover.value)return navigate(()=>store.enterCurrent(value)); }
function openRecord(id) { return navigate(()=>store.load(id)); }
function openTodo(todo=null) { editingTodo.value=todo;todoVersion.value=record.value.version;error.value='';drawer.value='todo'; }
async function saveTodo(todo, syncToLedger=false) {
  if (todoStale.value) return;
  if(await store.saveManualTodo(todo,todoVersion.value)) {
    if (syncToLedger && !editingTodo.value) {
      try {
        await request('/issues', {
          method: 'POST',
          body: {
            reason_type: '值班待办',
            show_in_handover: true,
            system_code: todo.sys || '未指定',
            urgency: '中',
            assignee: todo.owner || '',
            reporter: record.value?.people?.outgoing?.name || '值班员',
            title: todo.title,
            content_html: '<p>' + (todo.note || todo.title).replace(/</g, '&lt;') + '</p>',
          },
        });
      } catch (failure) { info.value='';error.value='本班待办已保存，台账同步失败。'+(failure.message||'请在事项台账中核实。'); }
    }
    drawer.value='todos';
  }
}
function requestRecollect(scenario=null) {
  if(!leaveChecks())return;
  nextScenario.value=scenario;
  if(record.value.phase==='DRAFT' && !Object.values(record.value.deliveries).some(item=>item?.status==='success'))store.refresh(scenario);
  else drawer.value='recollect';
}
async function recollect() { if(await store.refresh(nextScenario.value)){drawer.value=null;page.value='work';} }
function reviewCollection(value) {
  if(busy.value || !leaveChecks())return;
  pendingCollection.value=value;drawer.value='collection';
}
async function applyCollection() {
  if(await store.applyCollection(pendingCollection.value)){drawer.value=null;page.value='work';pendingCollection.value=null;}
  else {drawer.value=null;collectionNotice.value?.refresh();}
}
async function confirm() { if(await store.confirm())drawer.value='notice'; }
function downloadText() {
  const url=URL.createObjectURL(new Blob([record.value.notice],{type:'text/plain;charset=utf-8'}));
  const link=document.createElement('a');link.href=url;link.download='交接通知-'+record.value.handover_date+'-V'+record.value.revision+'.txt';link.click();setTimeout(()=>URL.revokeObjectURL(url),1000);
}
const shiftHeader=ref(null), assistant=ref(null), allModules=ref(false);
const isRecordPage=computed(()=>record.value && ['work','check'].includes(page.value));
const needPeople=computed(()=>['outgoing','incoming'].some(role=>record.value?.people?.[role]?.kind!=='ok'));
watch([page,()=>record.value?.id],()=>{
  allModules.value=false;
  window.scrollTo?.({top:0,behavior:'instant'});
});
async function selectPage(key){
  if(busy.value || !leaveChecks())return;
  if(!['work','check'].includes(key))return tab(key);
  if(!record.value || isHistory.value){
    if(!await store.enterCurrent())return;
  } else if(key==='work' && page.value==='work' && context.value==='test')return enterCurrent();
  allModules.value=false;
  store.setPage(key);
}
function switchLayout(){
  allModules.value=!allModules.value;
  window.scrollTo({top:0,behavior:'instant'});
}
function startHandover(){
  if(!leaveChecks() || busy.value)return;
  if(handoverStage.value && !canSubmit.value)drawer.value='preflight';
  else primary();
}
function openPanel(value) {
  if(!leaveChecks() || busy.value)return;
  if(value==='briefing')return openBriefing();
  drawer.value=value;
}
function dashboardAction(kind,value) {
  if(busy.value || !leaveChecks())return;
  if(drawer.value==='preflight')drawer.value=null;
  switch(kind){
    case 'open':return openPanel(value);
    case 'preflight':drawer.value='preflight';break;
    case 'retry':return store.recollectModule(value);
    case 'controls':if(isHistory.value)drawer.value='silences';else tab('controls');break;
    case 'people':return nextTick(()=>shiftHeader.value?.roster());
    case 'refresh':return requestRecollect();
    case 'gaps':return openCollectionGaps();
    case 'reasons':reasonGroup.value=value;drawer.value='reasons';break;
    case 'add':return openTodo();
    case 'bucket':changeFocusBucket.value=value;drawer.value='changes';break;
    case 'system':return openChangeSystem(value);
    case 'impact':return openChangeImpact(value);
    case 'ai':return openChangeSummary();
    case 'all':return switchLayout();
  }
}
onMounted(store.initialize);
</script>

<template>
  <OpsShell :record="record" :options="options" :page="page" :context="context" :busy="busy" :assistant-open="assistant?.open"
    @navigate="selectPage" @refresh="requestRecollect()" @sources="openPanel('about')" @assistant="assistant?.toggleFrom($event)">
  <main class="workspace" :class="{'matrix-workspace':record && page==='work'}">
    <header v-if="!isRecordPage && page==='history'" class="workspace-header">
      <div><h2>历史交接记录</h2>
        <p>按班次查看交接记录、接班核对与推送回执</p>
      </div>
      <button class="ops-btn" :disabled="busy" @click="enterCurrent">返回本次交接</button>
    </header>
    <div v-if="error" class="feedback error-message" role="alert">{{ error }}<button class="text-button" @click="error=''">收起</button></div>
    <div v-else-if="info" class="feedback success-message" role="status">{{ info }}</div>

    <template v-if="page==='settings' && pushSettings">
      <nav class="ops-settings-nav" aria-label="设置分类">
        <button v-for="[key,label] in settingsSections" :key="key" :disabled="busy" :aria-pressed="settingsSection===key" @click="showSettings(key)">{{label}}</button>
      </nav>
      <section class="settings-content">
      <SystemSelfCheck v-if="settingsSection==='diagnostics'" />
      <AiSettings v-if="settingsSection==='ai'" @dirty="dirtyAiSettings=$event" />
      <CollectionSettings v-if="settingsSection==='collection' && collectionSettings" :settings="collectionSettings" :busy="busy" @save="store.saveCollectionSettings" @refresh="navigate(store.loadPushSettings)" @dirty="dirtyCollectionSettings=$event" />
      <RetentionSettings v-if="settingsSection==='retention' && retentionSettings" :settings="retentionSettings" :busy="busy" @save="store.saveRetentionSettings" @refresh="navigate(store.loadPushSettings)" @dirty="dirtyRetentionSettings=$event" />
      <PushSettings v-if="settingsSection==='push'" :settings="pushSettings" :busy="busy" @save="store.savePushSettings" @refresh="navigate(store.loadPushSettings)" @dirty="dirtyGroupSettings=$event" />
      <ReminderSettings v-if="settingsSection==='reminders' && reminderSettings" :settings="reminderSettings" :busy="busy" :push-mode="pushSettings.push_mode" @save="store.saveReminderSettings" @refresh="navigate(store.loadPushSettings)" @dirty="dirtyReminderSettings=$event" />
      </section>
    </template>
    <IssueLedgerView v-else-if="page==='issues'" :runtime-mode="options?.runtime_mode || 'demo'" @open-handover="enterCurrent" />
    <OperationalControlsView v-else-if="page==='controls'" />
    <AnalyticsView v-else-if="page==='analytics'" />
    <HistoryView v-else-if="page==='history'" :records="history" :busy="busy" :trash="historyTrash" :stale="historyStale" :review="historyReview" @open="openRecord" @refresh="store.loadHistory(historyTrash)" @view="value=>navigate(()=>store.loadHistory(value))" @prepare="store.prepareHistoryManagement" @cancel="store.cancelHistoryManagement" @confirm="store.manageHistory" />
    <template v-else-if="record">
      <CollectionNotice v-if="context==='current'" ref="collectionNotice" :record="record" :busy="busy" :active="['work','check'].includes(page)" @apply="reviewCollection" />
      <p v-if="isHistory" class="hint">历史记录 · {{ record.handover_date }} · 只读。<button class="text-button" :disabled="busy" @click="tab('history')">返回历史列表</button></p>
      <p v-else-if="context==='test'" class="hint">联调测试 · {{ record.handover_date }}</p>
      <ShiftHeader ref="shiftHeader" :record="record" :model="model" :context="context" :page="page" :busy="busy" :editable="editable"
        :can-test="demoEnabled && options?.test_tools_enabled && !isHistory && page==='work'" :diff-expanded="diffExpanded"
        @pick="store.pick" @direction="direction" @open="openPanel" @preview="previewOnly" @primary="startHandover"
        @work="tab('work')" @demo="demo" @diff="toggleShiftDiff" />
      <template v-if="page==='work'">
        <div v-if="record.phase==='REJECTED' && !isHistory" class="ops-warning">
          <strong>接班人已退回</strong> {{ record.rejection?.category }} {{ record.rejection?.reason }}
          <button type="button" class="ops-link" @click="openPanel('notice')">查看退回通知</button>
        </div>
        <div v-if="handoverStage && blockingFailures.length" class="ops-warning" role="alert">
          {{handoverBlock}} <button class="ops-link" @click="drawer='preflight'">查看采集异常</button>
        </div>
        <div v-else-if="collectionGapLabels" class="ops-warning">
          {{collectionGapLabels}}采集异常，数据待核实。
          <button v-if="editable && gapSources.length" class="ops-link" @click="openCollectionGaps">修改说明</button>
        </div>
        <section v-if="diffExpanded" class="shift-diff-strip" aria-label="较上一班变化">
          <div class="diff-head">
            <strong>与上一班对比</strong>
            <div v-if="shiftDiff && shiftDiff.has_previous" class="diff-chips">
              <span class="diff-chip" :class="{bad:shiftDiff.alerts.new.length}">新增告警 <b>{{ shiftDiff.alerts.new.length }}</b></span>
              <span class="diff-chip" :class="{warn:shiftDiff.alerts.persistent.length}">跨班持续 <b>{{ shiftDiff.alerts.persistent.length }}</b></span>
              <span class="diff-chip ok">已解除告警 <b>{{ shiftDiff.alerts.resolved.length }}</b></span>
              <span class="diff-chip" :class="{bad:shiftDiff.inspections.new.length}">新增巡检异常 <b>{{ shiftDiff.inspections.new.length }}</b></span>
              <span v-if="shiftDiff.batch.remaining_delta!=null" class="diff-chip">批次余量变化 <b>{{ shiftDiff.batch.remaining_delta > 0 ? '+'+shiftDiff.batch.remaining_delta : shiftDiff.batch.remaining_delta }}</b></span>
              <span v-if="shiftDiff.online_switch_changes.length" class="diff-chip warn">自动切换变动 <b>{{ shiftDiff.online_switch_changes.length }}</b></span>
            </div>
            <span v-else class="muted" style="margin-right:auto">快速核对较上一班的新增/持续/已解除异常与切换变动</span>
            <button type="button" class="text-button" :disabled="diffLoading" @click="toggleShiftDiff">{{ diffLoading?'正在对比…':diffExpanded?'收起对比':'查看较上一班变化' }}</button>
          </div>
          <div v-if="diffExpanded" class="diff-details">
            <p v-if="diffLoading" class="muted">正在计算跨班差异…</p>
            <p v-else-if="diffError" role="alert" class="error-message">{{diffError}}</p>
            <p v-else-if="shiftDiff && !shiftDiff.has_previous" class="muted">当前为本模式下首条交接记录，暂无上一班历史快照可对比。</p>
            <template v-else-if="shiftDiff">
              <div v-if="shiftDiff.alerts.persistent.length"><strong>持续跨班未关闭告警 </strong><span v-for="a in shiftDiff.alerts.persistent.slice(0,4)" :key="a.key" class="diff-item">{{ a.system }} · {{ a.key }}（已持续 {{ a.shifts_persisted }} 班）</span></div>
              <div v-if="shiftDiff.alerts.new.length"><strong>本班新增告警 </strong><span v-for="a in shiftDiff.alerts.new.slice(0,4)" :key="a.key" class="diff-item">{{ a.system }} · {{ a.key }}</span></div>
              <div v-if="shiftDiff.inspections.new.length"><strong>新增巡检异常</strong> <span v-for="a in shiftDiff.inspections.new.slice(0,4)" :key="a.key" class="diff-item">{{a.system}} · {{a.key}}</span></div>
              <div v-if="shiftDiff.online_switch_changes.length"><strong>自动切换状态变动 </strong><span v-for="s in shiftDiff.online_switch_changes" :key="s.code" class="diff-item">{{ s.code }}（{{ s.previous?'开':'关' }} → {{ s.current?'开':'关' }}）</span></div>
              <div v-if="!shiftDiff.alerts.persistent.length && !shiftDiff.alerts.new.length && !shiftDiff.inspections.new.length && !shiftDiff.online_switch_changes.length" class="muted">本班较上一班（{{ shiftDiff.previous?.handover_date }}）无新增重大告警或开关变动。</div>
            </template>
          </div>
        </section>
        <div v-if="allModules" class="ops-layout-back"><button class="ops-btn" @click="switchLayout">← 返回工作台概览</button></div>
        <ShiftDashboard v-if="!allModules" :record="record" :model="model" :busy="busy" :editable="editable" :missing="missingReasons"
          :failures="handoverStage?blockingFailures:[]" :preparing="handoverStage" :history="isHistory" @action="dashboardAction"/>
        <OverviewCards v-else :record="record" :shift="shift" :editable="editable" :busy="busy" @open="drawer=$event" @reasons="openReasons" @add="openTodo()" @recollect-module="store.recollectModule" @open-controls="tab('controls')" @open-issues="tab('issues')" @open-change-system="openChangeSystem" @open-change-impact="openChangeImpact" @open-change-summary="openChangeSummary" />
      </template>
      <template v-else>
        <ConfirmationView :record="record" :busy="busy" :read-only="isHistory" @check="(id,checked)=>store.check(id,{checked})" @note="(id,note)=>store.check(id,{note})" @bulk="store.bulk" @bulk-module="store.bulkModule" @dirty="dirtyChecks=$event" @confirm="confirm" @reject="handleReject" @resume-reminder="store.resumeReminder" @progress-saved="store.reloadCurrentSummary" @push="drawer='notice'" />
        <section class="panel"><header class="section-heading"><h2>当前交接通知</h2><button class="text-button" @click="drawer='notice'">{{ isHistory?'查看通知':'查看 / 编辑 / 推送' }}</button></header><pre class="notice-text">{{ record.notice }}</pre></section>
      </template>
    </template>
    <section v-else class="panel empty-state"><p>{{ busy?'正在读取交接记录…':'当前没有可显示的交接记录。' }}</p><button v-if="!busy" class="button primary" @click="enterCurrent">进入本次交接</button></section>
  </main>
  </OpsShell>

  <AppModal v-if="drawer && record" :class="{'rights-detail-modal':drawer==='rights','workspace-modal':['inspection','alerts','changes','todos','report','maintenance','alert_events','online','batch'].includes(drawer)}" :title="modalTitle" :close-disabled="busy || dirtyNotice || dirtyReasons || dirtyGaps || dirtyTodo" :wide="['brief','notice','briefing','report','about','inspection','alerts','changes','todos','maintenance','alert_events','online','batch'].includes(drawer)" @close="closeDrawer">
    <section v-if="drawer==='preflight'" class="preflight">
      <p role="status">{{handoverBlock || '交班必填内容已齐全，请核对图片简报和通知正文。'}}</p>
      <div class="preflight-row">
        <div><b>交接人员</b><span>{{record.people?.outgoing?.name||'待指定'}} → {{record.people?.incoming?.name||'待指定'}}</span></div>
        <button v-if="needPeople" class="ops-btn" @click="dashboardAction('people')">选择人员</button>
        <strong v-else>已指定</strong>
      </div>
      <div class="preflight-row">
        <div><b>数据采集</b><span>{{blockingFailures.map(item=>item.label).join('、') || (collectionGapLabels?'已说明异常，请接班人核实':'核心来源已就绪')}}</span></div>
        <button v-if="blockingFailures.length" class="ops-btn" @click="dashboardAction(gapSources.length?'gaps':'refresh')">{{gapSources.length?'填写说明':'重新采集'}}</button>
        <strong v-else>{{collectionGapLabels?'已说明':'已完成'}}</strong>
      </div>
      <div v-for="group in pendingReasonGroups" :key="group.key" class="preflight-row">
        <div><b>{{group.label}}</b><span>{{group.count}} 项异常待填写</span></div>
        <button class="ops-btn" @click="dashboardAction('reasons',group.key)">填写原因</button>
      </div>
      <div v-if="!pendingReasonGroups.length" class="preflight-row"><b>异常原因</b><strong>已完成</strong></div>
      <div v-if="record.phase==='READY'" class="preflight-row">
        <b>推送回执</b>
        <button class="ops-link" @click="drawer='brief'">图片简报</button>
        <button class="ops-link" @click="drawer='notice'">文字通知</button>
      </div>
      <div class="form-actions">
        <button class="ops-btn" @click="closeDrawer">返回工作台</button>
        <button class="ops-btn accent" :disabled="!canSubmit" @click="primary">{{primaryLabel}}</button>
      </div>
    </section>
    <section v-if="drawer==='silences'" class="preflight">
      <div class="preflight-row" v-for="row in record.operational_control_items" :key="row.id">
        <div><b>{{row.system_code}} · {{row.target}}</b><span>{{row.summary}}</span><span>{{row.operator}} · 预计恢复 {{row.expected_restore_at}}</span></div>
        <strong>{{row.is_overdue?'已超期':'屏蔽中'}}</strong>
      </div>
      <p v-if="!record.operational_control_items?.length">本次快照未记录屏蔽明细。</p>
    </section>
    <p v-if="maintenanceNotice && ['brief','notice','resubmit'].includes(drawer)" class="hint" role="status">{{ maintenanceNotice }}</p>
    <p v-if="drawer==='resubmit' && error" class="error-message" role="alert">{{ error }}</p>
    <div v-if="['inspection','alerts','reasons'].includes(drawer)" v-show="!workspaceDetailOpen">
      <div v-if="drawer==='reasons'" class="ops-reason-note">
        <span>{{ (model.supplemental[reasonGroup] || D.coreSourceState(record,reasonGroup))?.time_window?.label }}</span>
        <button class="ops-link" :disabled="busy || dirtyReasons" @click="drawer=reasonGroup">查看{{titles[reasonGroup]}}明细</button>
      </div>
      <ExceptionReasons :key="drawer" :start-edit="drawer==='reasons'" :record="record" :group="drawer==='reasons'?reasonGroup:drawer" :busy="busy" :editable="editable && page==='work'"
        :save-reasons="store.saveExceptionReasons" :draft-reason="store.draftReason" @dirty="dirtyReasons=$event" />
      <p v-if="dirtyReasons && error" class="error-message" role="alert">{{ error }}</p>
    </div>
    <template v-if="['inspection','alerts','changes','todos'].includes(drawer)"><ItemWorkspace :record="record" :group="drawer" :busy="busy" :editable="editable" :mode="drawer==='todos' && !isHistory?'brief':'detail'" :initial-bucket="drawer==='changes'?changeFocusBucket:''" :initial-core-system="drawer==='changes'?changeFocusSystem:''" :initial-impact-filter="drawer==='changes'?changeFocusImpact:''" :auto-change-summary="drawer==='changes' && changeAutoSummary" @brief="selectBrief" @detail="workspaceDetailOpen=$event" @edit="id=>openTodo(record.manuals.find(item=>item.id===id))" @progress-saved="store.reloadCurrentSummary" /><button v-if="drawer==='todos' && !isHistory && !workspaceDetailOpen" class="button ghost" :disabled="!editable" @click="openTodo()">＋ 补充待办</button></template>
    <template v-else-if="drawer==='briefing'">
      <p v-if="briefingLoading" class="muted">正在聚合红黄绿三色口播要点…</p>
      <template v-else-if="briefingData">
        <div class="briefing-sections">
          <section class="briefing-box red">
            <h4>🔴 红色阻断 / 高优风险（{{ briefingData.red.length }}）</h4>
            <p v-if="!briefingData.red.length" class="muted">无红色阻断项</p>
            <ul v-else><li v-for="(line,i) in briefingData.red" :key="i">{{ line }}</li></ul>
          </section>
          <section class="briefing-box yellow">
            <h4>🟡 黄色进行中 / 待跟进（{{ briefingData.yellow.length }}）</h4>
            <p v-if="!briefingData.yellow.length" class="muted">无待跟进风险项</p>
            <ul v-else><li v-for="(line,i) in briefingData.yellow" :key="i">{{ line }}</li></ul>
          </section>
          <section class="briefing-box green">
            <h4>🟢 绿色正常项（{{ briefingData.green.length }}）</h4>
            <ul v-if="briefingData.green.length"><li v-for="(line,i) in briefingData.green" :key="i">{{ line }}</li></ul>
          </section>
        </div>
        <details class="briefing-raw"><summary>查看可复制口播文本</summary><pre class="notice-text">{{ briefingData.plain_text }}</pre></details>
        <div class="form-actions">
          <span v-if="briefingCopied" class="ok-copy">{{ briefingCopied }}</span>
          <button type="button" class="button ghost" @click="copyBriefing(briefingData.plain_text, '纯文本口播稿')">一键复制纯文本</button>
          <button type="button" class="button primary" @click="copyBriefing(briefingData.markdown, 'Markdown 摘要')">一键复制 Markdown</button>
        </div>
      </template>
    </template>
    <template v-else-if="drawer==='brief' || drawer==='notice'">
      <div class="preview-tabs"><button class="button" :class="drawer==='brief'?'selected':'ghost'" :disabled="busy || dirtyNotice" @click="previewTab('brief')">图片预览</button><button class="button" :class="drawer==='notice'?'selected':'ghost'" :disabled="busy || dirtyNotice" @click="previewTab('notice')">消息预览 / 编辑</button></div>
      <p class="hint">{{ channelText }}接收群：{{ previewGroup }}</p>
      <p v-if="drawer==='notice' && collectionGapLabels" class="hint">{{ collectionGapLabels }}数据待核实。{{ record.phase.startsWith('CONFIRMED')?'接班人已确认知悉。':'接班时需逐项确认知悉。' }}</p>
      <div v-if="jointPreview && !earlyPreview" class="joint-delivery-status">
        <strong>交班发送顺序</strong>
        <span>① 图片简报 · {{ deliveryLabel(record.deliveries.brief) }}</span>
        <span>② 交接信息 · {{ deliveryLabel(record.deliveries.notice) }}</span>
      </div>
      <p v-if="jointPreview && !earlyPreview && handoverBlock" class="handover-block">
        {{ handoverBlock }}
        <span v-if="pendingReasonGroups.length" class="pending-reason-links" role="group" aria-label="按模块填写异常原因">
            <button v-for="group in pendingReasonGroups" :key="group.key" type="button" :disabled="busy || dirtyNotice" @click="openReasons(group.key)">{{ group.label }} · {{ group.count }} 项待填</button>
          </span>
      </p>
      <p v-if="drawer==='notice'" class="muted">{{ record.phase.startsWith('CONFIRMED') ? '闭环通知发到群内，不 @ 个人。' : '通知对象：'+(record.phase==='REJECTED' ? record.people.outgoing.name : record.people.incoming.name)+'。' }}</p>
      <p v-if="drawer==='brief' && imageLoading" class="muted" role="status">正在读取摘要图片…</p>
      <p v-if="drawer==='brief' && imageError" class="error-message" role="alert">{{ imageError }} <button class="text-button" :disabled="imageLoading" @click="loadBriefPreview(true)">重试读取图片</button></p>
      <p v-if="drawer==='brief'" class="hint">{{ briefTodoCount===null?'待办总数待核实':'共 '+briefTodoCount+' 条待办' }}，{{ record.brief_item_ids.length?'已选重点 '+record.brief_item_ids.length+' 条':briefTodoCount===null?'摘要待核实':'展示前 '+Math.min(5,briefTodoCount)+' 条' }}。<button v-if="editable" class="text-button" @click="drawer='todos'">选择图片重点</button></p>
      <img v-if="drawer==='brief' && image" :key="image" class="brief-image" :src="image" alt="当前版本的交接图片简报" @load="imageLoaded" @error="imageFailed">
      <NoticeEditor v-if="drawer==='notice'" :record="record" :busy="busy" :read-only="isHistory" @save="store.saveNotice" @dirty="dirtyNotice=$event" />
      <p v-if="error" class="error-message" role="alert">{{ error }}</p>
      <template v-for="kind in (jointPreview ? ['brief','notice'] : [drawer])" :key="kind">
        <p v-if="record.deliveries[kind]?.error" class="error-message">{{ kind==='brief'?'图片简报':'文字通知' }}：{{ record.deliveries[kind].error }}</p>
        <div v-if="record.deliveries[kind]?.status==='unknown' && !isHistory" class="unknown-resolve-box">
          <strong>⚠️ {{ kind==='brief'?'图片简报':'文字通知' }} 推送结果未知（人工核实解锁）</strong>
          <p class="muted">请先在企微接收群核实消息是否已送达，再填写核实依据进行解锁：</p>
          <div class="unknown-resolve-row">
            <input v-model="resolveNote" maxlength="200" placeholder="例如：已在值班大群核实图片未到达" :disabled="busy" />
            <button type="button" class="button ghost small" :disabled="busy || resolveNote.trim().length < 2" @click="handleResolveDelivery(kind,'confirmed_sent')">确认已送达</button>
            <button type="button" class="button primary small" :disabled="busy || resolveNote.trim().length < 2" @click="handleResolveDelivery(kind,'mark_failed')">确认未送达并解锁重发</button>
          </div>
        </div>
      </template>
      <div class="form-actions">
        <a v-if="drawer==='brief' && image && !imageLoading" class="button ghost" :href="image" :download="'交接简报-'+record.handover_date+'-V'+record.revision+'.png'">下载 PNG</a>
        <button v-else-if="drawer==='brief'" class="button ghost" disabled>下载 PNG</button>
        <button v-else class="button ghost" :disabled="dirtyNotice" @click="downloadText">下载文字</button>
        <span v-if="!jointPreview" class="muted">{{ deliveryLabel(record.deliveries[drawer]) }}</span>
        <button v-if="!earlyPreview && (jointPreview || (stageNotice && drawer==='notice'))" class="button review-confirm" :disabled="!canSendPreview" @click="sendPreview">
          {{ sendLabel }}{{ record.push_mode==='simulated'?'（模拟）':'' }}
        </button>
      </div>
    </template>
    <HandoverInfoDetails :record="record" v-else-if="drawer in infoTitles && model.supplemental[drawer]" :kind="drawer" :module="model.supplemental[drawer]" />
    <template v-else-if="drawer==='online' || drawer==='batch'">
      <SupplementalDetails :kind="drawer" :module="model.supplemental[drawer]" :record="record" :busy="busy" :editable="editable && page==='work'" :save-reasons="store.saveExceptionReasons" @dirty="dirtyReasons=$event" />
      <p v-if="drawer==='batch' && dirtyReasons && error" class="error-message" role="alert">{{ error }}</p>
    </template>
    <ManualTodoForm v-else-if="drawer==='todo'" :todo="editingTodo" :busy="busy" :stale="todoStale" :error="error" @dirty="dirtyTodo=$event" @save="saveTodo" @cancel="drawer=null" />
    <CollectionGapForm v-else-if="drawer==='collection-gaps'" :record="record" :sources="gapSources" :busy="busy" :error="error" @save="saveCollectionGaps" @dirty="dirtyGaps=$event" @cancel="drawer=null" />
    <template v-else-if="drawer==='resubmit'"><p>请先完成本轮的补充事项和人员调整，再开始下一轮交班。</p><p class="hint">下一轮需重新核对，上一轮记录保留。可继续编辑通知；修改交接内容需重新采集。此步不发送消息。</p><div class="form-actions"><button class="button ghost" :disabled="busy" @click="drawer=null">返回继续补充</button><button class="button primary" :disabled="busy" @click="prepareResubmit">开始下一轮并编辑通知</button></div></template>
    <template v-else-if="drawer==='recollect'"><p>重新采集后，本班补充与有效的人员选择保留。</p><p class="hint">原核对记录与回执保留；新版本需重新推送、重新核对。</p><div class="form-actions"><button class="button ghost" :disabled="busy" @click="drawer=null">取消</button><button class="button primary" :disabled="busy" @click="recollect">重新采集并生成新版本</button></div></template>
    <template v-else-if="drawer==='collection'">
      <p>将本次交接更新为后台最新采集的数据。</p>
      <p class="muted">采集于 {{ timeText(pendingCollection?.fetched_at) }}<template v-if="pendingCollection?.source==='sample'"> · 样例数据</template></p>
      <p class="hint">本班补充和有效的人员选择保留。已沿用的异常原因需重新核实，核对结果需按新数据重新填写，原版本保留在历史中。</p>
      <p v-if="pendingCollection?.status==='partial'" class="error-message">部分来源采集未成功，更新后请重新核实采集状态和缺项。</p>
      <div class="form-actions"><button class="button ghost" :disabled="busy" @click="drawer=null">暂不更新</button><button class="button primary" :disabled="busy" @click="applyCollection">确认更新数据</button></div>
    </template>
    <ReportView v-else-if="drawer==='report'" :record="record" />
    <template v-else-if="drawer==='about'">
      <div class="source-grid"><div><h3>采集与排班</h3><p>记录模式：{{ D.modeLabel(model.runtimeMode) }}</p><p>四类采集：{{ D.sourceLabel(record.snapshot.source) }}</p><p>值班人员：{{ D.sourceLabel(D.coreSourceState(record,'duty').source) }} · {{ D.statusLabel(D.coreSourceState(record,'duty').status) }}</p></div><div><h3>通知通道</h3><p>{{ channelText }}</p></div></div>
      <div class="table-wrap"><table><thead><tr><th>数据来源</th><th>来源类型</th><th>状态</th><th>说明</th></tr></thead><tbody><tr v-for="item in record.snapshot.requests" :key="item.key"><td>{{ titles[item.key] || item.label }}</td><td>{{ D.sourceLabel(D.coreSourceState(record,item.key).source) }}</td><td><span class="status-chip" :class="summaryTone(D.statusLabel(D.coreSourceState(record,item.key).status))">{{ D.statusLabel(D.coreSourceState(record,item.key).status) }}</span></td><td>{{ D.coreSourceState(record,item.key).message }}</td></tr><tr v-for="key in Object.keys(model.supplemental)" :key="key"><td>{{ key==='online'?'交易流量监控':titles[key] }}</td><td>{{ D.sourceLabel(model.supplemental[key].source) }}</td><td>{{ D.statusLabel(model.supplemental[key].status) }}</td><td>{{ model.supplemental[key].message }}</td></tr></tbody></table></div>
      <details v-if="demoEnabled && options?.test_tools_enabled && context==='test' && !record.is_current" class="test-settings"><summary>联调场景</summary><div class="form-grid"><label>采集场景<select :value="record.scenario" :disabled="busy" @change="requestRecollect($event.target.value)"><option value="sample">接口样例</option><option value="demo30">30 条联调模拟</option><option value="empty">全部为空</option><option value="partial">仅告警失败</option><option value="failed">全部失败</option></select></label><label>模拟推送场景<select v-model="failureMode" :disabled="busy || record.push_mode!=='simulated'"><option value="success">正常模拟推送</option><option value="brief-failed">图片推送失败</option><option value="notice-failed">通知推送失败</option></select></label></div></details>
      <ActivityHistory :record="record" />
    </template>
  </AppModal>
  <AiAssistant ref="assistant" docked :record="['work','check'].includes(page)?record:null" :suspended="!!drawer" />
  <div class="push-feedback" role="status" aria-live="polite" aria-atomic="true">
    <div v-if="pushToast" class="push-toast">
      <span class="push-toast-icon" aria-hidden="true">✓</span>
      <div><strong>{{ pushToast.title }}</strong><p>{{ pushToast.text }}</p></div>
      <button type="button" class="icon-button" aria-label="关闭推送提示" @click="dismissToast">×</button>
    </div>
  </div>
</template>

<style scoped>
.workspace { padding-bottom:104px; }
.workspace.matrix-workspace { padding-bottom:12px; }
.handover-submit .button.collection-gap-entry { min-height:28px; margin-top:6px; padding:4px 8px; font-size:12px; line-height:1.4; }
@media (pointer:coarse) { .handover-submit .button.collection-gap-entry { min-height:48px; } }
.push-feedback { position:fixed; z-index:100; top:18px; right:18px; max-width:calc(var(--app-viewport-width) - 36px); }
.push-toast { display:flex; align-items:flex-start; gap:12px; max-width:380px; padding:16px; border:1px solid #93c9ac; border-left:5px solid #218357; border-radius:10px; background:#f4fff7; color:#164d34; box-shadow:0 6px 24px #153e352b; }
.push-toast-icon { display:grid; place-items:center; flex:none; width:25px; height:25px; border-radius:50%; background:#217949; color:white; font-weight:700; }
.push-toast strong { font-size:16px; }
.push-toast p { margin:4px 0 0; font-size:13px; line-height:1.6; }
.push-toast button { flex:none; margin-left:4px; color:inherit; }
.shift-diff-strip { margin:0 0 12px; padding:9px 14px; border:1px solid #d7e3f1; border-radius:9px; background:#f7faff; font-size:12px; }
.diff-head { display:flex; align-items:center; flex-wrap:wrap; gap:8px 12px; }
.diff-head strong { color:#264266; font-size:12.5px; }
.diff-chips { display:flex; flex-wrap:wrap; gap:6px; margin-right:auto; }
.diff-chip { padding:2px 7px; border-radius:5px; background:#edf3fa; color:#4b6380; font-size:11.5px; }
.diff-chip.bad { background:#ffebef; color:#b32840; }
.diff-chip.warn { background:#fff4de; color:#965c10; }
.diff-chip.ok { background:#eaf7f0; color:#1f764d; }
.diff-details { margin-top:8px; padding-top:8px; border-top:1px dashed #d7e2f0; display:grid; gap:5px; color:#3d5573; }
.diff-item { display:inline-block; margin-right:10px; }
.briefing-sections { display:grid; gap:10px; margin-bottom:12px; }
.briefing-box { padding:10px 14px; border-radius:8px; border:1px solid #dce5f0; }
.briefing-box.red { border-color:#f0c0c8; background:#fff7f8; }
.briefing-box.yellow { border-color:#edd8ab; background:#fffcf4; }
.briefing-box.green { border-color:#c6e4d2; background:#f5fbf7; }
.briefing-box h4 { margin:0 0 6px; font-size:13px; color:#233d5c; }
.briefing-box ul { margin:0; padding-left:18px; display:grid; gap:4px; font-size:12.5px; line-height:1.55; }
.briefing-raw { margin-bottom:12px; font-size:12px; }
.ok-copy { color:#1d7c51; font-size:12px; margin-right:auto; }
.unknown-resolve-box { margin:10px 0; padding:10px 12px; border:1px solid #ecc6a0; border-radius:8px; background:#fffaf2; font-size:12px; }
.unknown-resolve-row { display:flex; flex-wrap:wrap; gap:8px; margin-top:6px; }
.unknown-resolve-row input { flex:1; min-width:200px; font-size:12px; padding:6px 10px; border:1px solid #cfdceb; border-radius:6px; }
</style>
