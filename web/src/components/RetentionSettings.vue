<script setup>
import {computed, onBeforeUnmount, ref, watch} from 'vue';
import {timeText} from '../domain/handover.js';
const props = defineProps({settings:{type:Object,required:true},busy:Boolean});
const emit = defineEmits(['save','dirty','refresh']);
const enabled = ref(true), days = ref(14), review = ref(null), acknowledged = ref(false);
const retentionDays = computed(() => /^\d+$/.test(String(days.value)) ? Number(days.value) : NaN);
const validation = computed(() => !Number.isInteger(retentionDays.value) || retentionDays.value<1 || retentionDays.value>3650 ? '请输入 1—3650 的整数天数。' : '');
const dirty = computed(() => enabled.value !== props.settings.enabled || retentionDays.value !== props.settings.retention_days);
const workerText = computed(() => !props.settings.enabled ? '自动清理：已关闭' :
  ({online:'自动清理任务：在线',offline:'自动清理任务：运行状态更新超时',unknown:'自动清理任务：未收到运行状态'})[props.settings.worker?.status] || '自动清理任务：状态待核实');
const cutoffDate = computed(() => {
  if (validation.value || !props.settings.cutoff_date) return '';
  const date = new Date(props.settings.cutoff_date+'T00:00:00Z');
  date.setUTCDate(date.getUTCDate()+props.settings.retention_days-retentionDays.value);
  return date.toISOString().slice(0,10);
});
function cancelReview() { review.value=null;acknowledged.value=false; }
function restore() { enabled.value=props.settings.enabled;days.value=props.settings.retention_days;cancelReview(); }
function beginSave() {
  if (props.busy || validation.value || !dirty.value) return;
  acknowledged.value=false;
  review.value={enabled:enabled.value,retention_days:retentionDays.value,expected_version:props.settings.version,cutoff_date:cutoffDate.value};
}
function confirmSave() {
  const pending=review.value;
  if (props.busy || !pending || pending.expected_version!==props.settings.version || (pending.enabled && !acknowledged.value)) return;
  emit('save',{enabled:pending.enabled,retention_days:pending.retention_days,expected_version:pending.expected_version});
  cancelReview();
}
watch(() => [props.settings.version,props.settings.enabled,props.settings.retention_days],restore,{immediate:true});
watch([enabled,days],cancelReview,{flush:'sync'});
watch(dirty,value=>emit('dirty',value),{immediate:true,flush:'sync'});
onBeforeUnmount(()=>emit('dirty',false));
</script>

<template>
  <section class="panel retention-settings" aria-labelledby="retention-settings-title">
    <header class="section-heading"><h2 id="retention-settings-title">交接记录保留周期</h2><span>{{ settings.enabled?'保留近 '+settings.retention_days+' 天':'自动清理已关闭' }}</span><button type="button" class="button ghost small" :disabled="busy" @click="emit('refresh')">重新读取配置</button></header>
    <p class="content-text">按交接日期计算，含今天。</p>
    <p class="retention-warning">到期记录（含回收站及关联数据）将永久删除，不可恢复。</p>
    <div class="retention-run-state"><span :class="{'error-message':settings.enabled && settings.worker?.status!=='online'}">{{ workerText }}</span><span v-if="settings.last_run_at">最近清理 {{ timeText(settings.last_run_at) }} · 已删除 {{ settings.last_deleted_count }} 条 · 暂缓 {{ settings.last_skipped_count }} 条</span><span v-if="settings.enabled && settings.worker?.status==='online' && settings.next_due_at">计划清理 {{ timeText(settings.next_due_at) }}</span></div>
    <p v-if="settings.message" class="hint">{{ settings.message }}</p>
    <div id="retention-saved-scope" class="retention-saved-scope" aria-label="当前已保存配置的清理范围">
      <strong>已保存范围：{{ settings.cutoff_date }} 起的记录</strong>
      <p>到期 {{ settings.eligible_count }} 条 · 发送中暂缓 {{ settings.protected_count }} 条<span v-if="!settings.enabled"> · 自动清理已关闭</span></p>
    </div>
    <form @submit.prevent="beginSave">
      <label class="retention-switch"><input v-model="enabled" type="checkbox" :disabled="busy || !!review">启用到期自动永久删除</label>
      <label class="retention-days" for="retention-days">保留天数（含今天）<input id="retention-days" v-model="days" type="number" min="1" max="3650" step="1" required :disabled="busy || !!review" :aria-invalid="!!validation" :aria-describedby="validation?'retention-validation':dirty?'retention-scope':'retention-saved-scope'"></label>
      <div class="retention-presets" aria-label="常用保留天数"><button v-for="value in [7,14,30,90]" :key="value" type="button" class="button ghost small" :class="{selected:retentionDays===value}" :disabled="busy || !!review" @click="days=value">{{ value }} 天</button></div>
      <p v-if="validation" id="retention-validation" class="error-message" role="alert">{{ validation }}</p>
      <p v-else-if="dirty" id="retention-scope" class="hint">拟保留 {{ cutoffDate }} 起的记录；{{ enabled?'到期数量保存后更新。':'自动清理关闭，不会删除记录。' }}</p>
      <div v-if="!review" class="form-actions"><span v-if="dirty" class="muted" role="status">尚未保存</span><button type="button" class="button ghost" :disabled="busy || !dirty" @click="restore">撤销修改</button><button type="submit" class="button primary" :disabled="busy || !!validation || !dirty">核对并保存保留设置</button></div>
      <section v-else class="retention-confirm" aria-label="确认保留设置">
        <h3>{{ review.enabled?'确认自动永久删除范围':'确认关闭自动清理' }}</h3>
        <p v-if="review.enabled && review.retention_days<settings.retention_days" class="retention-warning">保留周期从 {{ settings.retention_days }} 天缩短至 {{ review.retention_days }} 天，更多记录将到期，请核对日期。</p>
        <p v-if="review.enabled">保留近 {{ review.retention_days }} 天（含今天），最早保留日 {{ review.cutoff_date }}。后台将永久删除 {{ review.cutoff_date }} 之前的交接记录，包括回收站记录及关联快照、核对记录、推送回执；发送中的记录暂缓。</p>
        <p v-else>关闭后不再自动清理。保留天数设为 {{ review.retention_days }} 天，对应最早保留日 {{ review.cutoff_date }}；已经永久删除的内容无法恢复。</p>
        <p v-if="review.enabled" class="hint">保存只更新规则；自动清理任务在线后按计划执行。</p>
        <label v-if="review.enabled" class="retention-acknowledgment"><input v-model="acknowledged" type="checkbox" :disabled="busy">我已核对保留日期，理解上述内容将永久删除且不可恢复。</label>
        <div class="form-actions"><button type="button" class="button ghost" :disabled="busy" @click="cancelReview">返回修改</button><button type="button" class="button primary" :disabled="busy || (review.enabled && !acknowledged)" @click="confirmSave">{{ review.enabled?'确认并保存设置':'确认关闭并保存' }}</button></div>
      </section>
    </form>
  </section>
</template>

<style scoped>
.retention-run-state{display:flex;flex-wrap:wrap;gap:6px 20px;color:#647991;font-size:12px;margin-top:12px}.retention-warning{color:#906036;font-size:13px;line-height:1.7}.retention-saved-scope{padding:12px 14px;margin-top:14px;background:#f5f7fa;border-radius:8px;font-size:12px;color:#60748b}.retention-saved-scope p{margin:6px 0 0;line-height:1.7}.retention-switch,.retention-acknowledgment{display:flex;align-items:flex-start;gap:9px;font-size:13px;line-height:1.7;margin:18px 0 12px}.retention-switch input,.retention-acknowledgment input{margin:4px 0 0;flex-shrink:0}.retention-days{display:grid;gap:7px;max-width:320px;font-size:13px}.retention-presets{display:flex;flex-wrap:wrap;gap:7px;margin:10px 0}.retention-confirm{margin-top:16px;padding:16px;border:1px solid #ead5b0;background:#fffaf0;border-radius:8px;font-size:13px;line-height:1.7}.retention-confirm h3{margin:0 0 8px;font-size:14px}.retention-confirm p{margin:8px 0}
</style>
