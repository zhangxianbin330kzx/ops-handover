<script setup>
import {computed} from 'vue';
import {timeText} from '../domain/handover.js';

const props = defineProps({snapshot:{type:Object,required:true}, busy:Boolean, readOnly:Boolean, compact:Boolean});
const emit = defineEmits(['recollect']);
const succeeded = computed(() => props.snapshot.requests.filter(item=>item.status==='ok').length);
const fetchedTime = computed(() => timeText(props.snapshot.fetched_at));
</script>

<template>
  <div class="collection-action" :class="{compact}" role="group" aria-label="数据采集">
    <div v-if="!compact" class="collection-status">
      <span class="collection-time"><span>交接数据时间</span><time :datetime="snapshot.fetched_at">{{ fetchedTime }}</time></span>
      <span class="collection-summary">{{ succeeded }} / {{ snapshot.requests.length }} 项成功</span>
    </div>
    <button v-if="!readOnly" type="button" class="collection-refresh" :disabled="busy" :title="'重新采集交接数据；当前数据时间：'+fetchedTime+'，'+succeeded+' / '+snapshot.requests.length+' 项成功'" @click="emit('recollect')">
      <svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M20 7v5h-5M4 17v-5h5" /><path d="M6.1 6.3A8 8 0 0 1 19.8 12M4.2 12a8 8 0 0 0 13.7 5.7" /></svg>
      <span>刷新</span>
    </button>
  </div>
</template>

<style scoped>
.collection-action{display:flex;align-items:center;justify-content:flex-end;gap:12px;min-width:0;max-width:100%}
.collection-status{display:flex;flex-direction:column;align-items:flex-end;gap:4px;min-width:0;font-size:11px;line-height:1.4;color:#6e809b}
.collection-time{display:flex;justify-content:flex-end;flex-wrap:wrap;gap:2px 6px}
.collection-time time{color:#506887;font-variant-numeric:tabular-nums;white-space:nowrap}
.collection-summary{color:#627996;font-variant-numeric:tabular-nums}
.collection-refresh{display:inline-flex;align-items:center;justify-content:center;flex-shrink:0;gap:7px;min-width:128px;min-height:40px;padding:8px 14px;border:1px solid #3567b5;border-radius:8px;background:#3567b5;box-shadow:0 2px 6px #1b3e7324;color:#fff;font-size:13px;font-weight:600;line-height:1.4;white-space:nowrap;transition:background .15s ease,box-shadow .15s ease}
.collection-refresh svg{width:17px;height:17px;flex:none}
.collection-refresh:hover:not(:disabled){background:#28559c;box-shadow:0 3px 10px #1b3e7330}
.collection-action.compact .collection-refresh{min-width:64px;border-color:#ffffff38;background:#ffffff16;color:#f1f6fe;box-shadow:none}
.collection-action.compact .collection-refresh:hover:not(:disabled){background:#ffffff28;border-color:#9fc1ef80}
.collection-refresh:focus-visible{outline:3px solid #85a9f0;outline-offset:3px}
.collection-refresh:disabled{box-shadow:none}
@media(max-width:650px){.collection-action{width:100%;justify-content:space-between}.collection-status{align-items:flex-start}.collection-time{justify-content:flex-start}}
@media(prefers-reduced-motion:reduce){.collection-refresh{transition:none}}
</style>
