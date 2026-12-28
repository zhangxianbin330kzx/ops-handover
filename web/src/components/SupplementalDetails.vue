<script setup>
import {computed, ref, shallowRef, watch} from 'vue';
import D from '../domain/ops-data.js';
import BatchDetails from './BatchDetails.vue';
import TrafficSystems from './TrafficSystems.vue';
const props = defineProps({kind:{type:String, required:true}, module:{type:Object, required:true},
  record:Object, busy:Boolean, editable:Boolean, saveReasons:Function});
const emit = defineEmits(['dirty']);
const batchDirty = ref(false), retainedBatch = shallowRef([]);
const batchRows = computed(() => props.module.status==='ok' && Array.isArray(props.module.data) ? props.module.data : batchDirty.value ? retainedBatch.value : null);
watch(() => props.module, value => {
  if (value.status==='ok' && Array.isArray(value.data)) retainedBatch.value=value.data;
}, {immediate:true});
function setDirty(value) { batchDirty.value=value;emit('dirty',value); }
</script>

<template>
  <p class="module-state" :class="[module.status==='error'?'error':module.status==='ok'?'info':'unknown',{'batch-source-state':kind==='batch' && module.status==='ok'}]">{{ module.source==='sample'?'样例数据 · ':'' }}{{ D.statusLabel(module.status) }}</p>
  <p v-if="module.status!=='ok'" class="muted supplemental-message" :role="module.status==='error'?'alert':'status'">{{ module.message }}</p>
  <template v-if="module.status==='ok' && kind==='online'">
    <TrafficSystems :rows="module.data" />
    <p class="muted traffic-summary">{{ D.switchSummary(module.data) }}</p>
  </template>
  <template v-else-if="kind==='batch'">
    <p v-if="batchDirty && (module.status!=='ok' || !Array.isArray(module.data))" class="hint" role="alert">批次来源已更新，暂保留原明细和未保存原因。请先复制或放弃草稿，再查看最新状态。</p>
    <BatchDetails v-if="batchRows" :rows="batchRows" :record="record" :busy="busy" :editable="editable" :save-reasons="saveReasons" @dirty="setDirty" />
    <template v-else-if="module.status==='ok'">
      <p class="content-text supplemental-summary">{{ module.data.summary || '摘要未提供' }}</p>
      <ul v-if="module.data.details.length" class="supplemental-lines"><li v-for="(line,index) in module.data.details" :key="index" class="content-text">{{ line }}</li></ul>
    </template>
  </template>
</template>

<style scoped>
.supplemental-summary,.traffic-summary { margin-top: 14px; }
.supplemental-message { white-space: pre-wrap; overflow-wrap: anywhere; }
.supplemental-lines { padding-left: 20px; font-size: 13px; line-height: 1.8; }
.module-state.batch-source-state { padding:0;background:none;border:0;font-size:11px;color:#72839c; }
</style>
