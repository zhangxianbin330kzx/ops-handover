<script setup>
import {computed, onBeforeUnmount, ref, watch} from 'vue';
import {timeText} from '../domain/handover.js';
const props = defineProps({settings:{type:Object,required:true},busy:Boolean});
const emit = defineEmits(['save','dirty','refresh']);
const enabled = ref(true), interval = ref(15);
const minutes = computed(() => /^\d+$/.test(String(interval.value)) ? Number(interval.value) : NaN);
const validation = computed(() => !Number.isInteger(minutes.value) || minutes.value<1 || minutes.value>1440 ? '请输入 1—1440 的整数分钟。' : '');
const dirty = computed(() => enabled.value !== props.settings.enabled || minutes.value !== props.settings.interval_minutes);
const workerText = computed(() => !props.settings.enabled ? '自动采集：已关闭' :
  ({online:'自动采集任务：在线',offline:'自动采集任务：运行状态更新超时',unknown:'自动采集任务：未收到运行状态'})[props.settings.worker?.status] || '自动采集任务：状态待核实');
function restore() { enabled.value=props.settings.enabled; interval.value=props.settings.interval_minutes; }
function save() {
  if (props.busy || validation.value || !dirty.value) return;
  emit('save',{enabled:enabled.value,interval_minutes:minutes.value,expected_version:props.settings.version});
}
watch(() => [props.settings.version,props.settings.enabled,props.settings.interval_minutes],restore,{immediate:true});
watch(dirty,value=>emit('dirty',value),{immediate:true});
onBeforeUnmount(()=>emit('dirty',false));
</script>

<template>
  <section class="panel collection-settings" aria-labelledby="collection-settings-title">
    <header class="section-heading"><h2 id="collection-settings-title">自动采集</h2><span>{{ settings.enabled?'每 '+settings.interval_minutes+' 分钟':'已关闭' }}</span><button type="button" class="button ghost small" :disabled="busy" @click="emit('refresh')">重新读取配置</button></header>
    <p class="content-text">后台定时采集，确认后才更新交接数据。</p>
    <div class="collection-run-state"><span :class="{'error-message':settings.enabled && settings.worker?.status!=='online'}">{{ workerText }}</span><span v-if="settings.last_run_at">最近采集 {{ timeText(settings.last_run_at) }} · {{ {ok:'成功',partial:'部分来源未成功',error:'失败'}[settings.last_status] || '处理中' }}</span><span v-if="settings.enabled && settings.worker?.status==='online' && settings.next_due_at">计划采集 {{ timeText(settings.next_due_at) }}</span></div>
    <p v-if="settings.message" class="hint">{{ settings.message }}</p>
    <form @submit.prevent="save">
      <label class="collection-switch"><input v-model="enabled" type="checkbox" :disabled="busy">启用自动采集</label>
      <label class="collection-interval" for="collection-interval">采集间隔（分钟）<input id="collection-interval" v-model="interval" type="number" min="1" max="1440" step="1" required :disabled="busy" :aria-invalid="!!validation" aria-describedby="collection-validation"></label>
      <div class="collection-presets" aria-label="常用采集间隔"><button v-for="value in [5,15,30,60]" :key="value" type="button" class="button ghost small" :class="{selected:minutes===value}" :disabled="busy" @click="interval=value">{{ value }} 分钟</button></div>
      <p v-if="validation" id="collection-validation" class="error-message" role="alert">{{ validation }}</p>
      <div class="form-actions"><span v-if="dirty" class="muted" role="status">尚未保存</span><button type="button" class="button ghost" :disabled="busy || !dirty" @click="restore">撤销修改</button><button type="submit" class="button primary" :disabled="busy || !!validation || !dirty">保存采集设置</button></div>
    </form>
  </section>
</template>

<style scoped>
.collection-run-state{display:flex;flex-wrap:wrap;gap:6px 20px;color:#647991;font-size:12px;margin-top:12px}.collection-switch{display:flex;align-items:center;gap:9px;font-size:13px;margin:18px 0 12px}.collection-switch input{margin:0}.collection-interval{display:grid;gap:7px;max-width:320px;font-size:13px}.collection-presets{display:flex;flex-wrap:wrap;gap:7px;margin:10px 0}
</style>
