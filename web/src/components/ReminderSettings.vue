<script setup>
import {computed, onBeforeUnmount, ref, watch} from 'vue';
import {reminderContactError, reminderIntervals, reminderMinutes, reminderWorkerText} from '../domain/reminders.js';
import {timeText} from '../domain/handover.js';

const props = defineProps({settings:{type:Object,required:true}, busy:Boolean, pushMode:String});
const emit = defineEmits(['save','dirty','refresh']);
const enabled = ref(props.settings.enabled);
const choice = ref('15'), customMinutes = ref('15');
const maxReminders = ref(8), stopAfterHours = ref(12);
const contactName=ref(''),contactMobile=ref('');
const contact=computed(()=>contactName.value.trim() || contactMobile.value.trim()
  ? {name:contactName.value.trim(),mobilePhone:contactMobile.value.trim()} : null);
const minutes = computed(() => reminderMinutes(choice.value === 'custom' ? customMinutes.value : choice.value));
const dirty = computed(() => enabled.value !== props.settings.enabled || minutes.value !== props.settings.interval_minutes ||
  Number(maxReminders.value) !== (props.settings.max_reminders ?? 8) || Number(stopAfterHours.value) !== (props.settings.stop_after_hours ?? 12) ||
  (contact.value?.name || '')!==(props.settings.escalation_contact?.name || '') || (contact.value?.mobilePhone || '')!==(props.settings.escalation_contact?.mobilePhone || ''));
const validation = computed(() => {
  if (minutes.value === null) return '提醒间隔请输入 1—1440 的整数分钟。';
  const mr = Number(maxReminders.value), sh = Number(stopAfterHours.value);
  if (!Number.isInteger(mr) || mr < 1 || mr > 50) return '单轮最多提醒次数须为 1—50 的整数。';
  if (!Number.isInteger(sh) || sh < 1 || sh > 168) return '自动停止窗口须为 1—168 的整数小时。';
  return reminderContactError(contactName.value,contactMobile.value);
});
const workerText = computed(() => props.settings.enabled ? reminderWorkerText(props.settings.worker) : '未确认提醒：已关闭');

function restore() {
  enabled.value = props.settings.enabled;
  customMinutes.value = String(props.settings.interval_minutes);
  choice.value = reminderIntervals.includes(props.settings.interval_minutes) ? String(props.settings.interval_minutes) : 'custom';
  maxReminders.value = props.settings.max_reminders ?? 8;
  stopAfterHours.value = props.settings.stop_after_hours ?? 12;
  contactName.value=props.settings.escalation_contact?.name || '';
  contactMobile.value=props.settings.escalation_contact?.mobilePhone || '';
}
function choose(value) {
  if (value === 'custom' && choice.value !== 'custom') customMinutes.value = choice.value;
  choice.value = value;
}
function save() {
  if (props.busy || validation.value || !dirty.value) return;
  emit('save', {enabled:enabled.value, interval_minutes:minutes.value, max_reminders:Number(maxReminders.value), stop_after_hours:Number(stopAfterHours.value), escalation_contact:contact.value, expected_version:props.settings.version});
}
watch(() => [props.settings.version,props.settings.enabled,props.settings.interval_minutes,props.settings.max_reminders,props.settings.stop_after_hours], restore, {immediate:true});
watch(dirty, value => emit('dirty',value), {immediate:true});
onBeforeUnmount(() => emit('dirty',false));
</script>

<template>
  <section class="panel reminder-settings" aria-labelledby="reminder-settings-title">
    <header class="section-heading"><h2 id="reminder-settings-title">未确认提醒</h2><span>{{ settings.enabled?'已开启 · 每 '+settings.interval_minutes+' 分钟':'已关闭' }}</span><button type="button" class="button ghost small" :disabled="busy" @click="emit('refresh')">重新读取配置</button></header>
    <p class="content-text">图片和通知均推送成功后计时；首次提醒接班人，第 2 次起加入已配置的固定联系人。</p>
    <p :class="settings.enabled && settings.worker?.status!=='running'?'hint':'muted'">{{ workerText }}<template v-if="settings.enabled && settings.worker?.last_seen_at"> · 最近状态更新 {{ timeText(settings.worker.last_seen_at) }}</template></p>
    <p v-if="pushMode==='simulated'" class="hint">演示模式：仅生成模拟回执，不发送企业微信。</p>
    <p v-else-if="pushMode==='wecom-unconfigured'" class="hint">请先配置企业微信机器人和接收群。</p>
    <form @submit.prevent="save">
      <label class="reminder-switch"><input v-model="enabled" type="checkbox" :disabled="busy">启用未确认提醒</label>
      <div class="form-grid reminder-fields">
        <label for="reminder-interval">提醒间隔<select id="reminder-interval" :value="choice" :disabled="busy" @change="choose($event.target.value)"><option v-for="value in reminderIntervals" :key="value" :value="String(value)">每 {{ value }} 分钟</option><option value="custom">自定义分钟数</option></select></label>
        <label v-if="choice==='custom'" for="reminder-custom-minutes">自定义间隔（分钟）<input id="reminder-custom-minutes" v-model="customMinutes" type="number" min="1" max="1440" step="1" required :disabled="busy" :aria-invalid="!!validation" aria-describedby="reminder-validation"></label>
        <label for="reminder-max-count">单轮最多提醒次数（防刷屏护栏）<input id="reminder-max-count" v-model.number="maxReminders" type="number" min="1" max="50" step="1" required :disabled="busy"></label>
        <label for="reminder-stop-hours">超时自动停止窗口（小时）<input id="reminder-stop-hours" v-model.number="stopAfterHours" type="number" min="1" max="168" step="1" required :disabled="busy"></label>
      </div>
      <fieldset class="reminder-contact" :disabled="busy">
        <legend>固定联系人</legend>
        <div class="form-grid reminder-fields">
          <label for="reminder-contact-name">联系人姓名<input id="reminder-contact-name" v-model="contactName" type="text" maxlength="60" autocomplete="off" placeholder="填写固定联系人姓名" aria-describedby="reminder-contact-help"></label>
          <label for="reminder-contact-mobile">手机号<input id="reminder-contact-mobile" v-model="contactMobile" type="tel" maxlength="32" autocomplete="off" placeholder="填写企业微信绑定的手机号" aria-describedby="reminder-contact-help"></label>
        </div>
        <p id="reminder-contact-help" class="muted">选填；姓名、手机号需同时填写，留空仅提醒接班人。</p>
      </fieldset>
      <p v-if="validation" id="reminder-validation" class="error-message" role="alert">{{ validation }}</p>
      <p v-if="dirty" class="hint">保存不立即发送；修改开关或间隔会重新计时，联系人修改从下一条提醒生效。</p>
      <details class="settings-details"><summary>更多提醒规则</summary>
        <p>提醒发至本轮交班原群。首次交班通知不计入提醒次数，同一手机号只 @ 一次。</p>
        <p>修改联系人不清零次数或重置计时；确认或重新采集后停止旧轮次提醒。发送结果未知时继续暂停，需先核实。</p>
        <p>关闭页面不影响后台计时。</p>
      </details>
      <div class="form-actions"><span v-if="dirty" class="muted" role="status">尚未保存</span><button type="button" class="button ghost" :disabled="busy || !dirty" @click="restore">撤销修改</button><button type="submit" class="button primary" :disabled="busy || !!validation || !dirty">{{ busy?'正在保存…':'保存提醒设置' }}</button></div>
    </form>
  </section>
</template>

<style scoped>
.reminder-switch{display:flex;align-items:center;gap:9px;font-size:13px;margin:18px 0 12px}.reminder-switch input{margin:0}.reminder-fields{max-width:640px}.reminder-settings>.muted{margin-top:8px}
.reminder-contact{padding:16px;margin:20px 0 14px;border:1px solid #dce5f0;border-radius:9px;min-width:0;max-width:680px}.reminder-contact legend{font-size:13px;font-weight:600;color:#36577f;padding:0 5px}.reminder-contact>.muted{line-height:1.7;margin:0 0 12px}.reminder-contact>.muted:last-child{margin:10px 0 0}
.settings-details{margin:12px 0;color:#647991;font-size:12px;line-height:1.7}.settings-details summary{cursor:pointer;color:#45658c;width:fit-content}.settings-details p{margin:7px 0}.settings-details summary:focus-visible{outline:2px solid #6392dd;outline-offset:3px}
</style>
