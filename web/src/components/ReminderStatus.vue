<script setup>
import {computed, onBeforeUnmount, ref, toRef} from 'vue';
import {useReminderStatus} from '../composables/useReminderStatus.js';
import {reminderCountdown, reminderWorkerText} from '../domain/reminders.js';
import {timeText} from '../domain/handover.js';

const props = defineProps({record:{type:Object,required:true}, busy:Boolean});
const emit = defineEmits(['resume']);
const {status,loading,error,refresh} = useReminderStatus(toRef(props,'record'),toRef(props,'busy'));
const currentTime = ref(Date.now());
const resumeNote = ref('');
const expanded=ref(false);
const timer = setInterval(() => { currentTime.value = Date.now(); },1000);
onBeforeUnmount(() => clearInterval(timer));
const stateText = computed(() => ({waiting:'已开启',disabled:'已关闭',stopped:'本轮已停止',blocked:'已暂停，需核实',expired:'已达上限自动停止',not_scheduled:'本轮未安排提醒'})[status.value?.state] || '状态待核实');
const countdown = computed(() => reminderCountdown(status.value?.next_due_at,currentTime.value));
function doResume() {
  if (!resumeNote.value.trim()) return;
  emit('resume', resumeNote.value.trim());
  resumeNote.value = '';
}
</script>

<template>
  <aside class="reminder-status" aria-label="未确认提醒状态">
    <div class="reminder-status-heading"><strong>未确认提醒</strong><span v-if="status" class="badge" :class="status.state==='blocked'?'bad':status.state==='waiting' && status.worker?.status==='running'?'ok':'subtle'">{{ stateText }}</span><span v-else class="muted">{{ loading?'正在读取…':'状态待核实' }}</span><span class="muted" v-if="!expanded && status?.state==='waiting' && status.worker?.status==='running' && countdown && !error">下次提醒 {{countdown}}</span><button v-if="status" class="text-button" :aria-expanded="expanded" @click="expanded=!expanded">{{expanded?'收起详情':'查看详情'}}</button><button class="text-button" :disabled="busy || loading" @click="refresh">刷新提醒状态</button></div>
    <p v-if="error" class="error-message" role="alert">提醒状态读取失败：{{ error }}<span v-if="status"> · 下方为上次读取结果。</span></p>
    <template v-if="status && (expanded || error || ['expired','blocked'].includes(status.state) || (status.state==='waiting' && status.worker?.status!=='running'))">
      <p class="content-text"><template v-if="status.state==='waiting'">每 {{ status.interval_minutes }} 分钟提醒 · </template>已提醒 {{ status.sent_count }} 次<template v-if="status.max_reminders">（上限 {{ status.max_reminders }} 次 / {{ status.stop_after_hours }} 小时）</template><template v-if="status.last_sent_at"> · 最近一次 {{ timeText(status.last_sent_at) }}</template></p>
      <p v-if="status.state==='waiting' && status.next_due_at" class="muted">下次计划：{{ timeText(status.next_due_at) }}<template v-if="status.worker?.status==='running' && !error">（{{ countdown }}）</template></p>
      <p v-if="status.state==='waiting' && status.next_due_at" class="muted">第 {{ status.sent_count+1 }} 次自动提醒：@ 接班人<template v-if="status.sent_count>=1 && status.escalation_contact_name">，同时 @ {{ status.escalation_contact_name }}</template><template v-else-if="status.sent_count>=1">（固定联系人未配置）</template></p>
      <p v-if="status.state==='waiting' && !status.next_due_at" class="muted">本次提醒正在处理，发送状态以回执为准。</p>
      <div v-if="status.state==='blocked'" class="blocked-recovery">
        <p class="reminder-warning">{{ status.error || '上次提醒未确认成功，请核实外部发送结果；不会自动重发。' }}</p>
        <div class="resume-bar">
          <input v-model="resumeNote" maxlength="200" placeholder="填写人工核实结果（如：已确认企微群未重复发送）" :disabled="busy" />
          <button type="button" class="button ghost small" :disabled="busy || resumeNote.trim().length < 2" @click="doResume">人工核实并恢复提醒</button>
        </div>
      </div>
      <p v-if="status.state==='expired'" class="muted">本轮未确认提醒已触发防刷屏上限（最多 {{ status.max_reminders }} 次或 {{ status.stop_after_hours }} 小时）并自动停止。</p>
      <p v-if="status.state==='waiting' && status.worker?.status!=='running'" class="reminder-warning">{{ reminderWorkerText(status.worker) }}，当前无法保证按时提醒，请联系管理员检查。</p>
      <p v-if="status.state==='not_scheduled'" class="muted">本轮无提醒计划；新交班图片和通知均推送成功后计时。</p>
      <p v-if="status.state==='waiting'" class="muted">确认或重新采集后，本轮提醒自动停止。</p>
    </template>
  </aside>
</template>

<style scoped>
.reminder-status{background:#f5f8fc;border:1px solid #dfe7f1;border-radius:8px;padding:12px 14px;margin:12px 0 18px}.reminder-status-heading{display:flex;align-items:center;gap:10px;flex-wrap:wrap;margin-bottom:5px}.reminder-status-heading strong{font-size:12px}.reminder-status-heading button{margin-left:auto}.reminder-status p{margin-top:5px}.reminder-warning{color:#a16124;font-size:12px;line-height:1.7}
.resume-bar{display:flex;gap:8px;margin-top:8px;flex-wrap:wrap}.resume-bar input{flex:1;min-width:220px;font-size:12px;padding:6px 10px;border:1px solid #cfdceb;border-radius:6px}
</style>
