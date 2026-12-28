<script setup>
import {computed, onBeforeUnmount, ref, watch} from 'vue';

const props = defineProps({settings: {type: Object, required: true}, busy: Boolean});
const emit = defineEmits(['save', 'dirty', 'refresh']);
const groupId = ref(props.settings.group_id);
const dirty = computed(() => groupId.value !== props.settings.group_id);
const validation = computed(() => {
  if (!groupId.value.trim()) return '请输入默认群 ID。';
  if (groupId.value.length > 200) return '默认群 ID 最多 200 个字符。';
  if (!/^[0-9]+$/u.test(groupId.value.trim())) return '群 ID 只能包含数字。';
  return '';
});
const channel = computed(() => ({
  simulated: '模拟推送，未发送企业微信',
  wecom: '企业微信',
  'wecom-unconfigured': '企业微信尚未配置',
})[props.settings.push_mode] || '通道状态未提供');
const source = computed(() => ({saved: '已保存配置', environment: '默认配置', default: '系统默认', unconfigured: '尚未配置'})[props.settings.source] || '来源未提供');

function restore() { groupId.value = props.settings.group_id; }
function save() {
  if (props.busy || validation.value || !dirty.value) return;
  emit('save', {group_id: groupId.value.trim(), expected_version: props.settings.version});
}

watch(() => [props.settings.version, props.settings.group_id], restore);
watch(dirty, value => emit('dirty', value), {immediate: true});
onBeforeUnmount(() => emit('dirty', false));
</script>

<template>
  <section class="panel" aria-labelledby="push-settings-title">
    <header class="section-heading"><h2 id="push-settings-title">默认推送群</h2><span>{{ source }}</span><button type="button" class="button ghost small" :disabled="busy" @click="emit('refresh')">重新读取配置</button></header>
    <p class="muted">当前通道：{{ channel }}</p>
    <p v-if="dirty" class="content-text">已保存群 ID：<code>{{ settings.group_id || '未配置' }}</code></p>
    <form class="push-settings-form" @submit.prevent="save">
      <div class="form-grid">
        <label class="full" for="push-group-id"><span>默认群 ID <span class="required">*</span></span>
          <input id="push-group-id" v-model="groupId" name="groupId" inputmode="numeric" required maxlength="200" autocomplete="off" spellcheck="false" :disabled="busy" :aria-invalid="!!validation" aria-describedby="push-group-help push-group-validation" placeholder="例如 00123456789012345678">
        </label>
      </div>
      <p id="push-group-help" class="muted">纯数字，保留开头的 0（最多 200 位）。</p>
      <p v-if="validation" id="push-group-validation" class="error-message" role="alert">{{ validation }}</p>
      <p class="hint">图片、文字共用此群；保存不发送，重试仍发原群。</p>
      <div class="form-actions">
        <span v-if="dirty" class="muted" role="status">尚未保存</span>
        <button type="button" class="button ghost" :disabled="busy || !dirty" @click="restore">撤销修改</button>
        <button type="submit" class="button primary" :disabled="busy || !!validation || !dirty">{{ busy ? '正在保存…' : '保存默认群 ID' }}</button>
      </div>
    </form>
  </section>
</template>

<style scoped>
.push-settings-form { margin-top: 18px; }
</style>
