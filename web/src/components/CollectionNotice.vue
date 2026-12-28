<script setup>
import {computed, toRef} from 'vue';
import {useCollectionStatus} from '../composables/useCollectionStatus.js';
import {timeText} from '../domain/handover.js';
const props = defineProps({record:{type:Object,required:true}, busy:Boolean, active:Boolean});
const emit = defineEmits(['apply']);
const {status,error,loading,refresh} = useCollectionStatus(toRef(props,'record'),toRef(props,'busy'),toRef(props,'active'));
defineExpose({refresh});
const visible = computed(() => props.active && (error.value || status.value?.available || status.value?.status === 'error'));
</script>

<template>
  <aside v-if="visible" class="collection-notice" :class="{warning:error || status?.status!=='ok'}" aria-label="自动采集状态" role="status">
    <div v-if="error"><strong>新数据检查失败</strong><p>{{ error }}</p></div>
    <div v-else>
      <strong>{{ status.status==='error'?'自动采集失败':status.status==='partial'?'有新采集结果 · 部分来源未成功':'有新数据可用' }}</strong>
      <p><template v-if="status.fetched_at">{{ timeText(status.fetched_at) }}<span v-if="status.source==='sample'"> · 样例数据</span> · </template>{{ status.message || '当前交接内容尚未更新。' }}</p>
      <p v-if="status.available && !status.can_apply">本轮已发起交班，新数据不会覆盖原记录。</p>
    </div>
    <button v-if="!error && status?.available && status.can_apply" type="button" class="button small" :disabled="busy || loading" @click="emit('apply',{...status,record_id:record.id,record_version:record.version})">更新交接数据</button>
    <button v-else-if="error" type="button" class="button ghost small" :disabled="busy || loading" @click="refresh">重试检查</button>
  </aside>
</template>

<style scoped>
.collection-notice{display:flex;align-items:center;justify-content:space-between;gap:16px;margin:0 0 16px;padding:13px 16px;border:1px solid #bfd3ef;border-radius:10px;background:#f1f7ff;color:#31577e}.collection-notice strong{font-size:13px}.collection-notice p{font-size:12px;line-height:1.7;margin:4px 0 0;overflow-wrap:anywhere}.collection-notice button{flex-shrink:0}.collection-notice.warning{border-color:#ead5b0;background:#fffaf0;color:#80602f}@media(max-width:600px){.collection-notice{align-items:flex-start;flex-direction:column}}
</style>
