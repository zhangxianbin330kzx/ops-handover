<script setup>
import {summaryTone} from '../domain/overview.js';
import {onBeforeUnmount, ref, watch} from 'vue';
import {request} from '../api.js';
import {timeText} from '../domain/handover.js';
import {deliveryLabel} from '../domain/delivery.js';
import ExceptionReasons from './ExceptionReasons.vue';

const props = defineProps({record: {type: Object, required: true}});
const activity = ref({events: [], delivery_history: []});
const loading = ref(false), error = ref('');
const rounds = ref({}), roundEpoch = ref(0);
let activityEpoch = 0;

async function loadActivity() {
  const epoch = ++activityEpoch;
  loading.value = true;
  error.value = '';
  activity.value = {events: [], delivery_history: []};
  try {
    const result = await request(`/handovers/${props.record.id}/activity`);
    if (epoch === activityEpoch) activity.value = result;
  } catch (failure) {
    if (epoch === activityEpoch) error.value = failure.message;
  } finally {
    if (epoch === activityEpoch) loading.value = false;
  }
}

async function loadRound(number) {
  if (rounds.value[number]?.loading || rounds.value[number]?.data) return;
  const epoch = roundEpoch.value;
  rounds.value[number] = {loading: true, error: '', data: null};
  try {
    const data = await request(`/handovers/${props.record.id}/rounds/${number}`);
    if (epoch === roundEpoch.value) rounds.value[number] = {loading: false, error: '', data};
  } catch (failure) {
    if (epoch === roundEpoch.value) rounds.value[number] = {loading: false, error: failure.message, data: null};
  }
}

function toggleRound(event, number) {
  if (event.target.open) loadRound(number);
}

watch(() => [props.record.id, props.record.version], loadActivity, {immediate: true});
watch(() => JSON.stringify([props.record.id, props.record.round_history]), () => {
  roundEpoch.value += 1;
  rounds.value = {};
}, {immediate: true});
onBeforeUnmount(() => { activityEpoch += 1; roundEpoch.value += 1; });

const archiveLabels = {recollected: '重新采集前保存', rejected: '退回时保存', confirmed: '确认时保存'};
</script>

<template>
  <section aria-label="流程与历史记录">
    <p v-if="loading" class="muted" role="status">正在读取流程记录与推送回执…</p>
    <p v-if="error" class="content-text" role="alert">{{ error }} <button class="text-button" @click="loadActivity">重新读取</button></p>

    <h3 class="subheading">流程记录</h3>
    <template v-if="!loading && !error">
      <p v-if="!activity.events.length" class="muted">尚无流程记录。</p>
      <ol v-else class="timeline">
        <li v-for="event in activity.events" :key="event.id"><p>{{ event.message }}</p><time>{{ timeText(event.at) }}</time></li>
      </ol>
    </template>

    <h3 class="subheading">历轮核对与批注</h3>
    <p v-if="!record.round_history?.length" class="muted">尚无已归档轮次。</p>
    <details v-for="round in record.round_history" :key="`${roundEpoch}:${round.round}`" class="test-settings" @toggle="toggleRound($event, round.round)">
      <summary>第 {{ round.round }} 轮 · V{{ round.revision }} · <span class="status-chip" :class="summaryTone(round.phase_label)">{{ round.phase_label }}</span> · 已核对 {{ round.checked }} / {{ round.total }} · 批注 {{ round.annotated }} 条 · {{ timeText(round.archived_at) }}</summary>
      <p v-if="rounds[round.round]?.loading" class="muted" role="status">正在读取本轮核对记录…</p>
      <p v-if="rounds[round.round]?.error" class="content-text" role="alert">{{ rounds[round.round].error }} <button class="text-button" @click="loadRound(round.round)">重试本轮</button></p>
      <template v-if="rounds[round.round]?.data">
        <p class="muted">交班 {{ rounds[round.round].data.people.outgoing.name }} → 接班 {{ rounds[round.round].data.people.incoming.name }}；{{ archiveLabels[round.archive_reason] || '确认时保存' }}</p>
        <p v-if="rounds[round.round].data.rejection" class="content-text">退回：{{ rounds[round.round].data.rejection.category }} — {{ rounds[round.round].data.rejection.reason }}</p>
        <ExceptionReasons :record="rounds[round.round].data" />
        <article v-for="item in rounds[round.round].data.items" :key="item.id" class="receipt-record">
          <strong>{{ rounds[round.round].data.checks[item.id] ? '已核对' : '未核对' }} · {{ item.title }}</strong>
          <p v-if="rounds[round.round].data.notes[item.id]" class="content-text">批注：{{ rounds[round.round].data.notes[item.id] }}</p>
        </article>
      </template>
    </details>

    <div class="receipt-heading"><h3 class="subheading">推送回执历史</h3><button class="text-button" :disabled="loading" @click="loadActivity">刷新流程与回执</button></div>
    <template v-if="!loading && !error">
      <p v-if="!activity.delivery_history.length" class="muted">尚无推送任务。</p>
      <article v-for="item in activity.delivery_history" :key="item.task_id" class="receipt-record">
        <strong>V{{ item.revision }} · {{ item.kind === 'brief' ? '图片' : item.kind === 'reminder' ? '未确认提醒' : '通知' }} · {{ item.stage }}</strong>
        <span><span class="status-chip" :class="summaryTone(deliveryLabel(item))">{{ deliveryLabel(item) }}</span> · 尝试 {{ item.attempts }} 次</span>
        <p class="muted">接收群：{{ item.group_id || '未记录' }}</p>
        <p v-if="item.error" class="content-text">{{ item.error }}</p>
        <p v-if="item.receipt?.gateway_response" class="muted">网关回执：HTTP {{ item.receipt.gateway_response.http_status }}<template v-if="item.receipt.gateway_response.retCode"> · 返回码 {{ item.receipt.gateway_response.retCode }}</template><template v-if="item.receipt.gateway_response.retMsg"> · {{ item.receipt.gateway_response.retMsg }}</template></p>
        <code v-if="item.receipt">{{ item.receipt.receipt_id }}</code>
      </article>
    </template>
  </section>
</template>

<style scoped>
.receipt-heading{display:flex;align-items:center;justify-content:space-between;gap:12px}
</style>
