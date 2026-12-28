<script setup>
import {computed, nextTick, onBeforeUnmount, onMounted, ref, toRef, watch} from 'vue';
import {timeText} from '../domain/handover.js';
import {useModuleReview} from '../composables/useModuleReview.js';
import D from '../domain/ops-data.js';
import AppModal from './AppModal.vue';
import SupplementalDetails from './SupplementalDetails.vue';
import RightsDetails from './RightsDetails.vue';
import HandoverInfoDetails from './HandoverInfoDetails.vue';
import {infoTitles} from '../domain/handover-info.js';
import ItemWorkspace from './ItemWorkspace.vue';
import ReminderStatus from './ReminderStatus.vue';
const props = defineProps({record:Object, busy:Boolean, readOnly:Boolean});
const emit = defineEmits(['check','note','bulk','bulk-module','confirm','push','dirty','reject','resume-reminder','progress-saved']);
const rejectOpen = ref(false), rejectCategory = ref('异常原因不充分'), rejectReason = ref('');
const REJECT_CATEGORIES = ['异常原因不充分', '变更进度不明确', '待办交代不全', '遗漏重大告警或管控', '交接人员有误', '其他问题'];
function submitReject() {
  if (!rejectReason.value.trim() || rejectReason.value.trim().length < 4) return;
  emit('reject', rejectCategory.value, rejectReason.value.trim());
  rejectOpen.value = false;
  rejectReason.value = '';
}
const checked = computed(() => props.record.summary.checked);
const pending = computed(() => !props.readOnly && props.record.phase==='PENDING_CONFIRM');
const peopleReady = computed(() => ['outgoing','incoming'].every(role => props.record.people?.[role]?.kind==='ok'));
const dirty = ref(false), activeHeading = ref(null), moduleHeading = ref(null), reviewActions = ref(null);
function setDirty(value) { dirty.value=value;emit('dirty',value); }
const {modules,activeKey,activeModule,completedCount,allComplete,notice,select,continueReview} = useModuleReview(toRef(props,'record'), {
  busy:toRef(props,'busy'),readOnly:toRef(props,'readOnly'),dirty,
});
const activeIndex = computed(() => modules.value.findIndex(module => module.key===activeKey.value));
const supplemental = computed(() => D.supplementalFromRecord(props.record));
const batch = computed(() => supplemental.value.batch);
const activeInfo = computed(() => activeKey.value in infoTitles ? supplemental.value[activeKey.value] : null);
const activeGap = computed(() => props.record.summary.groups[activeKey.value]?.collection_gap);
const activeWindowLabel = computed(() => {
  const key = activeKey.value;
  if (!key || key === 'final') return '';
  if (key in supplemental.value) return supplemental.value[key]?.time_window?.label || '';
  return D.coreSourceState(props.record, key)?.time_window?.label || '';
});
function onKeyDown(e) {
  if (props.busy || dirty.value || rejectOpen.value) return;
  const tag = (e.target?.tagName || '').toUpperCase();
  if (['INPUT','TEXTAREA','SELECT','BUTTON'].includes(tag) || e.target?.isContentEditable) return;
  const keys = [...modules.value.map(m => m.key), 'final'];
  const idx = keys.indexOf(activeKey.value);
  if (e.key === 'j' || e.key === 'J') {
    if (idx >= 0 && idx < keys.length - 1) select(keys[idx + 1]);
  } else if (e.key === 'k' || e.key === 'K') {
    if (idx > 0) select(keys[idx - 1]);
  }
}
onMounted(() => window.addEventListener('keydown', onKeyDown));
const moduleGuide = computed(() => {
  if (!pending.value) return '选择模块查看核对结果与批注。';
  if (!activeModule.value) return '请查看各模块的核对结果。';
  if (activeGap.value) {
    const guide = props.record.checks[activeGap.value.id]
      ? '已确认知悉采集异常。' : '查看采集异常说明后，点击“确认已知悉采集异常”。';
    return activeModule.value.total > 1 ? guide + '本模块的其他事项请单独核对。' : guide;
  }
  if (activeKey.value === 'rights') return '可按工单号搜索，核对所选工单或当前页。';
  if (activeInfo.value) return '请查看全部记录后确认本模块。';
  if (activeKey.value === 'batch') return '请查看本班批次监控并确认核对结果。';
  return '勾选事项后点击“核对所选”，整个模块完成后进入下一模块。';
});
const infoAction = computed(() => {
  if (!activeInfo.value) return '';
  if (activeModule.value.complete) return '取消本项核对';
  if (activeInfo.value.status !== 'ok') return '已知悉，待核实';
  const count = activeInfo.value.row_count ?? activeInfo.value.data.length;
  return count ? '已核对'+activeModule.value.title+'（'+count+' 条）' : '确认本次无记录';
});
function awaitingVerification(module) {
  return Boolean(props.record.summary.groups[module.key]?.collection_gap) ||
    ((module.key === 'batch' || module.key in infoTitles) && supplemental.value[module.key]?.status !== 'ok');
}
function status(module) {
  if (awaitingVerification(module)) return module.complete?'已知悉 · 待核实':'待核实';
  if (props.record.summary.groups[module.key].request_status!=='ok') return '数据待更新';
  if (module.complete) return '已完成';
  if (module.key===activeKey.value && pending.value) return '正在核对';
  return module.checked ? '未完成' : '待核对';
}
watch(activeKey, async (value,previous) => {
  if (!previous || value===previous) return;
  await nextTick();
  activeHeading.value?.focus({preventScroll:true});
  const target = moduleHeading.value || activeHeading.value;
  target?.scrollIntoView({block:'nearest'});
});
const currentTime = ref(Date.now());
const timer = setInterval(() => { currentTime.value=Date.now(); },1000);
onBeforeUnmount(() => { clearInterval(timer); window.removeEventListener('keydown', onKeyDown); });
const countdown = computed(() => {
  if(!props.record.deadline) return '未启动';
  const seconds=Math.max(0,Math.ceil((Date.parse(props.record.deadline)-currentTime.value)/1000));
  return seconds ? String(Math.floor(seconds/60)).padStart(2,'0')+':'+String(seconds%60).padStart(2,'0') : '已超时';
});
</script>

<template>
  <section class="panel check-panel module-review">
    <header class="section-heading"><h2>{{ pending?'按模块核对交接事项':'按模块查看核对结果' }}</h2><strong>已完成 {{ completedCount }} / {{ modules.length }} 个模块</strong></header>
    <div class="progress-track" role="progressbar" aria-label="全部事项核对进度" :aria-valuenow="checked" :aria-valuemax="record.summary.total" :aria-valuemin="0"><span :style="{width:(record.summary.total ? checked/record.summary.total*100 : 100)+'%'}"></span></div>
    <div class="check-toolbar"><span class="muted">第 {{ record.round }} 轮 · {{ pending?'剩余确认时间 '+countdown:record.phase_label }}</span><span class="muted">事项 {{ checked }} / {{ record.summary.total }} · 已保存批注 {{ record.summary.annotated }} 条 · 快捷键 J/K 切换模块</span></div>
    <ReminderStatus :record="record" :busy="busy" @resume="emit('resume-reminder', $event)" />
    <nav aria-label="模块核对步骤" class="module-steps">
      <ol>
        <li v-for="(module,index) in modules" :key="module.key">
          <button :class="{active:activeKey===module.key,complete:module.complete}" :aria-current="activeKey===module.key?'step':undefined" :disabled="busy || dirty" @click="select(module.key)">
            <span class="module-step-number" aria-hidden="true">{{ module.complete?'✓':index+1 }}</span>
            <span class="module-step-text"><strong>{{ module.title }}</strong><span>{{ status(module) }} · {{ module.checked }} / {{ module.total }}</span></span>
          </button>
        </li>
        <li><button class="module-final-step" :class="{active:activeKey==='final'}" :aria-current="activeKey==='final'?'step':undefined" :disabled="busy || dirty" @click="select('final')"><span class="module-step-number" aria-hidden="true">{{ modules.length+1 }}</span><span class="module-step-text"><strong>{{ readOnly?'核对汇总':'最终确认' }}</strong><span>{{ allComplete?'全部事项已核对':'还有 '+(record.summary.total-checked)+' 项待核对' }}</span></span></button></li>
      </ol>
    </nav>
    <p class="module-guide">{{ moduleGuide }}</p>
    <p v-if="notice" class="module-transition" role="status">{{ notice }}</p>
    <p v-if="dirty" class="hint">请先保存或丢弃批注，再切换模块或确认。</p>

    <template v-if="activeModule">
      <header ref="moduleHeading" class="module-heading module-review-heading">
        <p class="muted module-heading-index">模块 {{ activeIndex+1 }} / {{ modules.length }}</p>
        <h3 ref="activeHeading" class="module-heading-title" tabindex="-1">{{ activeModule.title }}<span v-if="activeWindowLabel" class="window-pill">{{ activeWindowLabel }}</span></h3>
        <div v-if="pending" ref="reviewActions" class="module-review-actions" role="group" :aria-label="activeModule.title+'核对操作'">
          <button v-if="activeModule.key==='batch'" type="button" class="button small" :class="activeModule.complete?'review-undo':'review-confirm'" :disabled="busy || dirty" @click="emit('bulk',['batch-review'],!activeModule.complete)">
            {{ activeModule.complete?'取消本项核对':batch.status==='ok'?'确认已核对批次监控':'确认已知悉批次状态待核实' }}
          </button>
          <button v-if="activeGap" type="button" class="button small" :class="record.checks[activeGap.id]?'review-undo':'review-confirm'" :disabled="busy || dirty" @click="emit('check',activeGap.id,!record.checks[activeGap.id])">
            {{ record.checks[activeGap.id]?'撤销知悉确认':'确认已知悉采集异常' }}
          </button>
        </div>
        <div class="module-heading-status"><strong>{{ activeModule.checked }} / {{ activeModule.total }} 项已核对</strong><span class="badge" :class="awaitingVerification(activeModule)?'unknown':activeModule.complete?'ok':'subtle'">{{ status(activeModule) }}</span></div>
      </header>
      <div v-if="activeGap" class="module-state unknown collection-gap-note">
        <strong>{{ activeGap.label }} · {{ D.statusLabel(activeGap.status) }}，待核实</strong>
        <p>{{ activeGap.note }}</p>
      </div>
      <template v-if="activeModule.key==='batch'">
        <SupplementalDetails kind="batch" :module="batch" :record="record" :busy="busy" />
      </template>
      <RightsDetails v-else-if="activeKey==='rights'" :key="record.id+':'+record.revision" :module="activeInfo" :checks="record.checks" :editable="pending"
        :busy="busy || dirty" :review-actions="reviewActions" @check="(id,checked)=>emit('check',id,checked)" @bulk="(ids,checked)=>emit('bulk',ids,checked)" />
      <template v-else-if="activeInfo">
        <HandoverInfoDetails :key="activeKey" :kind="activeKey" :module="activeInfo" :record="record">
          <Teleport v-if="pending && reviewActions" :to="reviewActions">
            <button type="button" class="button small" :class="activeModule.complete?'review-undo':'review-confirm'" :disabled="busy || dirty" @click="emit('bulk',[activeKey+'-review'],!activeModule.complete)">{{ infoAction }}</button>
          </Teleport>
        </HandoverInfoDetails>
      </template>
      <ItemWorkspace v-else-if="!activeGap || activeModule.total>1" :record="record" :busy="busy" :editable="pending" :group="activeModule.key" :mode="pending?'check':'review'" :review-actions="reviewActions" module-review @note="(id,value)=>emit('note',id,value)" @bulk="(ids,value)=>emit('bulk',ids,value)" @bulk-module="(group,count)=>emit('bulk-module',group,count)" @dirty="setDirty" @progress-saved="emit('progress-saved')" />
      <div class="module-footer"><span class="muted">{{ awaitingVerification(activeModule) && activeModule.complete?'已知悉来源状态，数据仍待核实。':activeModule.key==='batch'?(activeModule.complete?'本项已核对。':'请核对本班批次状态。'):activeModule.complete?'本模块已完成。':'本模块还有 '+(activeModule.total-activeModule.checked)+' 项未核对（含筛选外事项）。' }}</span><button v-if="activeModule.complete && pending" class="button review-confirm small" :disabled="busy || dirty" @click="continueReview">{{ allComplete?'进入最终确认':'继续下一待核对模块' }}</button></div>
    </template>

    <section v-else-if="activeKey==='final'" class="module-final" aria-label="交接核对汇总">
      <header class="module-heading"><div><p class="muted">{{ readOnly?'核对汇总':'最后一步' }}</p><h3 ref="activeHeading" tabindex="-1">{{ allComplete?'全部模块已核对':'仍有模块未完成' }}</h3></div><span class="badge" :class="record.phase.startsWith('CONFIRMED')?'ok':'subtle'">{{ record.phase_label }}</span></header>
      <div class="module-result-list"><div v-for="module in modules" :key="module.key"><span class="module-result-name"><span class="badge" :class="awaitingVerification(module)?'unknown':module.complete?'ok':'subtle'">{{ awaitingVerification(module)?status(module):module.complete?'已完成':'待核对' }}</span><strong>{{ module.title }}</strong></span><span>{{ module.checked }} / {{ module.total }} 项</span><button class="text-button" :class="{'review-row-action':pending && !module.complete}" :disabled="busy || dirty" @click="select(module.key)">{{ module.complete?'回看核对结果':'继续核对' }}</button></div></div>
      <div class="confirmation-people"><span>交班人 <b>{{ record.people.outgoing.name }}</b></span><span>接班人 <b>{{ record.people.incoming.name }}</b></span><span>确认时间 <b>{{ timeText(record.confirmed_at) }}</b></span></div>
      <p class="muted">确认后承接本轮事项的后续跟进，原工单保持不变。</p>
      <p v-if="pending && !peopleReady" class="hint" role="status">请选择有效的交班人和接班人。请返回交接概览，重新采集后选择人员并重新交班。</p>
      <p v-else-if="pending && allComplete" class="module-ready">所有模块已核对，请确认接班。</p>
      <div v-if="!readOnly" class="form-actions">
        <button v-if="pending" type="button" class="button ghost danger-outline" :disabled="busy || dirty" @click="rejectOpen=true">退回交班人补充</button>
        <button v-if="!allComplete && pending" class="button review-confirm" :disabled="busy || dirty" @click="continueReview">继续未完成模块</button>
        <button class="button review-confirm" :disabled="busy || !pending || !allComplete || !peopleReady || dirty" @click="emit('confirm')">确认接班</button>
        <button v-if="['REJECTED','CONFIRMED','CONFIRMED_WITH_NOTE'].includes(record.phase)" class="button review-confirm" :disabled="busy || record.deliveries.notice?.status==='success'" @click="emit('push')">{{ record.phase==='REJECTED'?'推送退回通知':'推送闭环通知' }}</button>
      </div>
    </section>
  </section>

  <AppModal v-if="rejectOpen" title="退回交班人补充修正" @close="rejectOpen=false">
    <p class="hint">退回后将立即停止本轮未确认提醒，交班人补充修正后可发起下一轮交接。</p>
    <form class="reject-form" @submit.prevent="submitReject">
      <label>退回分类
        <select v-model="rejectCategory">
          <option v-for="cat in REJECT_CATEGORIES" :key="cat" :value="cat">{{ cat }}</option>
        </select>
      </label>
      <label>退回说明（至少 4 个字，须写明缺失项或待核实点）
        <textarea v-model="rejectReason" rows="4" maxlength="2000" required placeholder="例如：变更 EXAMPLE-CHANGE-008 当前灰度步骤进度未交代清楚，请补充后再交班" />
      </label>
      <div class="form-actions">
        <button type="button" class="button ghost" @click="rejectOpen=false">取消</button>
        <button type="submit" class="button primary" :disabled="busy || rejectReason.trim().length < 4">确认退回</button>
      </div>
    </form>
  </AppModal>
</template>

<style scoped>
.collection-gap-note p{margin-top:4px;white-space:pre-wrap;overflow-wrap:anywhere}
.window-pill{margin-left:8px;font-size:11px;font-weight:400;padding:1px 7px;border-radius:4px;background:#eef4fc;color:#41628b;vertical-align:middle}
.danger-outline{color:#b12d42;border-color:#e9b7c0;margin-right:auto}
.danger-outline:hover:not(:disabled){background:#fff2f4}
.reject-form{display:grid;gap:12px}
.reject-form label{display:grid;gap:5px;font-size:12px;color:#3d5676;font-weight:500}
</style>
