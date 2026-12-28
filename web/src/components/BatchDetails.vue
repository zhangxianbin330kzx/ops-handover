<script setup>
import {computed, onBeforeUnmount, onMounted, ref, useId, watch} from 'vue';
import {batchIssueTypes, batchSummary, parseBatchAbnormalDetail} from '../domain/batch.js';
import ExceptionReasons from './ExceptionReasons.vue';

const props = defineProps({
  rows:{type:Array,required:true}, record:Object, busy:Boolean, editable:Boolean, saveReasons:Function,
});
const emit = defineEmits(['dirty']);
const query = ref(''), system = ref(''), onlyIssues = ref(false), expanded = ref(null), dirty = ref(false);
const container = ref(null), inlineWidth = ref(0);
const instanceId = useId();
const detailId = index => instanceId+'-batch-row-'+index;
const rowKey = row => JSON.stringify([row.system,row.region]);
const batch = computed(() => batchSummary(props.rows));
const rows = computed(() => batch.value.rows.map(row => ({...row, detail:parseBatchAbnormalDetail(row.abnormal_detail || '')})));
const systems = computed(() => [...new Set(rows.value.map(row => row.system))]);
const reasons = computed(() => new Map((props.record?.exception_items || []).filter(item => item.group==='batch')
  .map(item => [rowKey(item),item])));
const reasonFor = row => reasons.value.get(rowKey(row));
const needsAttention = row => row.is_abnormal || !!row.abnormal_detail?.trim();
const canExpand = row => needsAttention(row) || !!row.ignore_detail.trim() || !!reasonFor(row);
const isExpanded = row => expanded.value && rowKey(row)===rowKey(expanded.value);
const locked = computed(() => props.busy || dirty.value);
const visibleRows = computed(() => {
  const text = query.value.trim().toLocaleLowerCase();
  const matches = rows.value.filter(row => (!system.value || row.system===system.value) &&
    (!onlyIssues.value || needsAttention(row)) && (!text || (row.system+' '+row.region).toLocaleLowerCase().includes(text)));
  // Keep a conflicting refresh from unmounting an unsaved editor.
  if (dirty.value && expanded.value && !matches.some(isExpanded)) matches.unshift(expanded.value);
  return matches;
});
const groupFor = (row,type) => row.detail.groups.find(group => group.key===type.key);
function issueText(row,type) {
  const group = groupFor(row,type);
  if (group?.count) return group.count+' 个';
  return group || row.detail.hasUnparsed || (row.is_abnormal && !row.detail.groups.length) ? '待核实' : '无';
}
function open(row) {
  if (locked.value || isExpanded(row) || !canExpand(row)) return;
  expanded.value = {...row, reasonId:reasonFor(row)?.id};
}
function toggle(row) {
  if (locked.value) return;
  if (isExpanded(row)) expanded.value = null;
  else open(row);
}
function setDirty(value) { dirty.value=value; emit('dirty',value); }
watch(() => props.record?.id, () => {
  if (dirty.value) return;
  expanded.value=null;query.value='';system.value='';onlyIssues.value=false;
});
watch([rows,reasons,() => props.record?.revision,dirty], () => {
  if (dirty.value || !expanded.value) return;
  const current = rows.value.find(isExpanded);
  expanded.value=current ? {...current,reasonId:reasonFor(current)?.id} : null;
});
let observer;
onMounted(() => {
  if (!container.value) return;
  inlineWidth.value=container.value.clientWidth;
  observer=new ResizeObserver(([entry]) => { inlineWidth.value=entry.contentRect.width; });
  observer.observe(container.value);
});
onBeforeUnmount(() => { observer?.disconnect(); emit('dirty',false); });
</script>

<template>
  <section ref="container" class="batch-details" aria-label="批次监控明细">
    <div class="batch-toolbar">
      <input v-model="query" type="search" aria-label="搜索系统或机房" placeholder="搜索系统 / 机房" :disabled="locked" />
      <select v-model="system" aria-label="筛选系统" :disabled="locked"><option value="">全部系统</option><option v-for="name in systems" :key="name">{{ name }}</option></select>
      <label class="batch-only-issues"><input v-model="onlyIssues" type="checkbox" :disabled="locked" />仅看异常</label>
      <span class="batch-summary">{{ batch.systemCount }} 个系统 · {{ batch.groupCount }} 组机房 · 异常 <strong>{{ batch.abnormalCount }} 组</strong></span>
    </div>
    <p v-if="dirty" class="batch-draft-hint" role="status">原因尚未保存，请先保存或放弃修改，再切换或收起明细。</p>
    <div class="batch-table-wrap" tabindex="0" role="region" aria-label="批次监控表格，可左右滚动">
      <table class="batch-table" aria-label="系统机房批次明细">
        <thead><tr><th>系统</th><th>机房</th><th v-for="type in batchIssueTypes" :key="type.key">{{ type.label }}</th><th>忽略批次</th><th class="batch-number">未完成批次</th></tr></thead>
        <tbody>
          <template v-for="(row,index) in visibleRows" :key="rowKey(row)">
            <tr class="batch-main-row" :class="{'is-expanded':isExpanded(row),'is-clickable':canExpand(row) && !locked}"
              :tabindex="canExpand(row) ? 0 : undefined" :aria-expanded="canExpand(row) ? !!isExpanded(row) : undefined"
              :aria-controls="canExpand(row) ? detailId(index) : undefined" :aria-disabled="canExpand(row) && locked ? true : undefined"
              @click="toggle(row)" @keydown.enter.prevent="toggle(row)" @keydown.space.prevent="toggle(row)">
              <th scope="row">{{ row.system }}</th><td>{{ row.region }}</td>
              <td v-for="type in batchIssueTypes" :key="type.key">
                <span v-if="issueText(row,type)!=='无'" class="batch-count" :class="type.key">{{ issueText(row,type) }}</span>
                <span v-else class="batch-none">无</span>
              </td>
              <td><span v-if="row.ignore_detail.trim()" class="batch-count ignored">有</span><span v-else class="batch-none">无</span></td>
              <td class="batch-number">{{ row.job_remains }}<span class="batch-completion status-chip" :class="row.job_remains===0?'success':'warning'">{{ row.completionLabel }}</span></td>
            </tr>
            <tr v-if="isExpanded(row)" :id="detailId(index)" class="batch-expanded-row"><td colspan="7">
              <div class="batch-inline-detail" :style="{width:inlineWidth ? Math.max(0,inlineWidth-34)+'px' : undefined}">
                <h3>{{ row.system }} / {{ row.region }} <span>· 批次明细</span></h3>
                <p v-if="!row.is_abnormal && row.abnormal_detail?.trim()" class="batch-unknown">异常描述与接口状态不一致，请核实。</p>
                <p v-if="row.is_abnormal && !row.abnormal_detail?.trim()" class="batch-unknown">接口标记异常，未提供异常明细。</p>
                <p v-else-if="row.detail.hasUnparsed" class="batch-unknown">存在未识别的异常描述，请核对原文。</p>
                <div class="batch-lists">
                  <section v-for="type in batchIssueTypes" :key="type.key" class="batch-list-section" :class="type.key" :aria-label="type.label+'批次'">
                    <header><h4>{{ type.label }}</h4><span>{{ issueText(row,type) }}</span></header>
                    <ul v-if="groupFor(row,type)?.count" class="batch-name-list" tabindex="0" :aria-label="row.system+' / '+row.region+' '+type.label+'批次单号列表，可上下滚动'"><li v-for="name in groupFor(row,type).batches" :key="name">{{ name }}</li></ul>
                    <p v-else class="batch-list-empty">{{ issueText(row,type)==='无'?'无':groupFor(row,type)?'批次单号未提供':'明细待核实' }}</p>
                  </section>
                  <section class="batch-list-section ignored" aria-label="本机房忽略批次"><header><h4>忽略批次</h4><span>不计入异常</span></header>
                    <pre v-if="row.ignore_detail.trim()" class="batch-name-list batch-ignored-text" tabindex="0" :aria-label="row.system+' / '+row.region+' 忽略批次列表，可上下滚动'">{{ row.ignore_detail }}</pre><p v-else class="batch-list-empty">无</p>
                  </section>
                </div>
                <ExceptionReasons v-if="record && expanded.reasonId" :key="expanded.reasonId" :record="record" group="batch" :item-id="expanded.reasonId" inline :busy="busy" :editable="editable" :save-reasons="saveReasons" @dirty="setDirty" />
                <details v-if="row.abnormal_detail?.trim()" class="batch-original" :open="row.detail.hasUnparsed"><summary>原始异常描述{{ row.detail.hasUnparsed?' · 含未识别内容':'' }}</summary><p class="batch-raw">{{ row.abnormal_detail }}</p></details>
              </div>
            </td></tr>
          </template>
          <tr v-if="!visibleRows.length"><td colspan="7" class="batch-empty">没有符合筛选条件的系统 / 机房。</td></tr>
        </tbody>
      </table>
    </div>
    <p class="batch-footnote">剩余批次已扣除忽略项 · 异常与完成情况分别统计</p>
  </section>
</template>

<style scoped>
.batch-details{margin-top:12px;min-width:0;max-width:100%;color:#213653}.batch-toolbar{display:flex;align-items:center;gap:12px;flex-wrap:wrap;margin-bottom:16px}.batch-toolbar>input{width:230px}.batch-toolbar>select{width:150px}.batch-toolbar>input,.batch-toolbar>select{font-size:13px;padding:9px 11px}.batch-only-issues{display:flex;align-items:center;gap:7px;font-size:13px;white-space:nowrap}.batch-only-issues input{width:16px;height:16px;margin:0}.batch-summary{font-size:12px;color:#647991;margin-left:auto}.batch-summary strong{color:#29466e}.batch-draft-hint{margin:0 0 12px;font-size:12px;color:#88642e}.batch-table-wrap{overflow:auto;max-width:100%;border:1px solid #dce5f1;border-radius:7px}.batch-table{width:100%;min-width:780px;border-collapse:collapse;font-size:13px;text-align:left}.batch-table th,.batch-table td{padding:12px 14px;border-bottom:1px solid #e4ebf4;vertical-align:middle}.batch-table thead th{background:#f1f5fb;color:#607897;font-weight:600;white-space:nowrap}.batch-main-row>th{color:#29466e;font-weight:600;background:transparent;max-width:180px;overflow-wrap:anywhere}.batch-main-row>td:nth-child(2){max-width:140px;overflow-wrap:anywhere}.batch-main-row.is-clickable{cursor:pointer}.batch-main-row.is-clickable:hover{background:#f5f8fd}.batch-main-row.is-expanded,.batch-main-row.is-expanded:hover{background:#edf3fd}.batch-main-row:last-child>*{border-bottom:0}.batch-number{text-align:right;font-variant-numeric:tabular-nums}.batch-completion{margin-inline-start:5px;font-size:11px;white-space:nowrap}.batch-none{color:#94a0b1}.batch-count{font-weight:600;white-space:nowrap;color:#98702e}.batch-count.failed{color:#b64e48}.batch-count.ignored{color:#3b68a6}.batch-main-row:focus-visible{outline:2px solid #547fbd;outline-offset:-2px}.batch-details button:focus-visible,.batch-details summary:focus-visible,.batch-name-list:focus-visible{outline:2px solid #547fbd;outline-offset:2px}.batch-table .batch-expanded-row>td{padding:16px;background:#f8fbff}.batch-inline-detail{position:sticky;left:16px;max-width:100%;box-sizing:border-box}.batch-inline-detail>h3{font-size:14px;margin:0 0 14px;color:#29466e}.batch-inline-detail>h3 span{font-weight:500;color:#6a819e}.batch-lists{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));border:1px solid #e1e8f2;border-radius:5px;overflow:hidden;background:#fff}.batch-list-section{min-width:0;border-left:1px solid #e1e8f2}.batch-list-section:first-child{border-left:0}.batch-list-section header{display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:4px 8px;padding:9px 12px;background:#f1f5fb;font-size:11px;color:#98702e}.batch-list-section h4{margin:0;font-size:12px;font-weight:600;color:#375274}.batch-list-section.failed header>span{color:#b64e48}.batch-list-section.ignored header>span{color:#7b8da5}.batch-name-list{max-height:144px;overflow-y:auto;overflow-x:hidden;scrollbar-gutter:stable;overscroll-behavior:contain;list-style:none;margin:0;padding:0;font:12px/1.7 ui-monospace,SFMono-Regular,Consolas,monospace;color:#304968;white-space:normal;overflow-wrap:anywhere}.batch-name-list::-webkit-scrollbar{width:8px}.batch-name-list::-webkit-scrollbar-track{background:#f1f5fa}.batch-name-list::-webkit-scrollbar-thumb{background:#a3b3c9;border-radius:4px}.batch-name-list li{padding:6px 12px;border-bottom:1px solid #edf1f7}.batch-name-list li:last-child{border-bottom:0}.batch-name-list.batch-ignored-text{padding:6px 12px;white-space:pre-wrap;box-sizing:border-box}.batch-list-empty{margin:0;padding:12px;color:#8c9aad;font-size:12px}.batch-unknown{margin:8px 0;font-size:12px;line-height:1.7;color:#98702e}.batch-original{font-size:11px;color:#7389a5;margin-top:12px}.batch-original summary{cursor:pointer;width:fit-content}.batch-raw{max-height:180px;overflow:auto;white-space:pre-wrap;overflow-wrap:anywhere;font-size:12px;line-height:1.8;margin:8px 0 0}.batch-table .batch-empty{padding:22px;color:#7c8da4;text-align:center}.batch-footnote{margin:12px 0 0;font-size:11px;color:#7b8da5}
.batch-inline-detail :deep(.inline-reason){margin-top:16px}
@media(max-width:900px){.batch-lists{grid-template-columns:repeat(2,minmax(0,1fr))}.batch-list-section:nth-child(3){border-left:0}.batch-list-section:nth-child(n+3){border-top:1px solid #e1e8f2}.batch-summary{width:100%;margin-left:0}}
@media(max-width:600px){.batch-toolbar{gap:9px}.batch-toolbar>input{width:100%}.batch-toolbar>select{width:150px}.batch-table th,.batch-table td{padding:10px}.batch-table .batch-expanded-row>td{padding:16px}.batch-lists{grid-template-columns:minmax(0,1fr)}.batch-list-section{border-left:0}.batch-list-section+.batch-list-section{border-top:1px solid #e1e8f2}.batch-name-list{max-height:150px}}
</style>
