<script setup>
import {onBeforeUnmount, toRef, watch} from 'vue';
import {useNoticeDraft} from '../composables/useNoticeDraft.js';

const props = defineProps({record:{type:Object, required:true}, busy:Boolean, readOnly:Boolean});
const emit = defineEmits(['save', 'dirty']);
const {draft, dirty, stale, length, validation, lockReason, editable, canSave, canRestore, save, restore, discard}
  = useNoticeDraft(toRef(props, 'record'), {busy:toRef(props, 'busy'), readOnly:toRef(props, 'readOnly')});

function saveMessage() {
  const payload = save();
  if (payload) emit('save', payload);
}
function restoreGenerated() {
  const payload = restore();
  if (payload) emit('save', payload);
}
watch(dirty, value => emit('dirty', value), {immediate:true, flush:'sync'});
onBeforeUnmount(() => emit('dirty', false));
</script>

<template>
  <section class="notice-editor" aria-labelledby="notice-editor-title">
    <header class="section-heading"><h3 id="notice-editor-title">文字消息</h3><span role="status">{{ record.notice_customized ? '已人工编辑' : '自动生成' }}{{ dirty ? ' · 尚未保存' : ' · 已保存' }}</span></header>
    <p v-if="lockReason" class="hint">{{ lockReason }}</p>
    <p v-if="stale" class="error-message" role="alert">消息或交接阶段已变化，当前草稿暂不能保存。请先复制需要的内容，再放弃修改并读取最新正文。</p>
    <form @submit.prevent="saveMessage">
      <label class="notice-editor-label" for="notice-message-content">消息正文</label>
      <textarea id="notice-message-content" v-model="draft" class="notice-editor-content" rows="20" :readonly="!editable" :aria-invalid="!!validation" aria-describedby="notice-editor-help notice-editor-validation"></textarea>
      <p id="notice-editor-help" class="muted">{{ length }} / 100000 字符 · 保存不会发送消息。</p>
      <p v-if="validation" id="notice-editor-validation" class="error-message" role="alert">{{ validation }}</p>
      <div class="form-actions">
        <button type="button" class="button ghost" :disabled="busy || !dirty" @click="discard">放弃未保存修改</button>
        <button type="button" class="button ghost" :disabled="!canRestore" @click="restoreGenerated">恢复自动生成</button>
        <button type="submit" class="button primary" :disabled="!canSave">{{ busy ? '正在保存…' : '保存消息' }}</button>
      </div>
    </form>
  </section>
</template>

<style scoped>
.notice-editor { margin-top: 16px; min-width: 0; }
.notice-editor .section-heading { flex-wrap: wrap; align-items: flex-start; }
.notice-editor-label { display: block; margin-bottom: 8px; font-size: 13px; color: #526a8b; }
.notice-editor-content { display: block; width: 100%; height: clamp(180px,44vh,480px); height: clamp(180px,44dvh,480px); min-height: 180px; overflow: auto; line-height: 1.8; font-size: 13px; white-space: pre-wrap; overflow-wrap: anywhere; }
.notice-editor-content[readonly] { background: #f4f7fb; }
.notice-editor-content + .muted { margin-top: 8px; }
.notice-editor .error-message { margin: 10px 0; }
</style>
