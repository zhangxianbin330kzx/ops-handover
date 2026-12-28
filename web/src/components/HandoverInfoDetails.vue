<script setup>
import {summaryTone} from '../domain/overview.js';
import RightsDetails from './RightsDetails.vue';
import {computed, ref, shallowRef, watch} from 'vue';
import {request} from '../api.js';
import {infoTitles} from '../domain/handover-info.js';

const props = defineProps({kind:{type:String,required:true}, module:{type:Object,required:true},record:Object});
const loaded = shallowRef(null), error = ref(''), retry = ref(0);
const detailUrl = computed(() => props.module.row_count > 0 && props.module.status === 'ok'
  ? '/handovers/'+encodeURIComponent(props.record.id)+'/versions/'+props.record.revision+'?info='+props.kind : '');
watch([detailUrl,retry], async ([url], previous, onCleanup) => {
  loaded.value = null; error.value = '';
  if (!url) return;
  let active = true;
  onCleanup(() => { active = false; });
  try {
    const full = await request(url);
    if (active) {
      if (full.status !== 'ok' || !Array.isArray(full.data) || full.data.length !== props.module.row_count)
        throw new Error('版本明细与概览不一致，请刷新后重试');
      loaded.value = full.data;
    }
  } catch (failure) {
    if (active) error.value = failure.message;
  }
}, {immediate:true});
const rows = computed(() => loaded.value ?? props.module.data);
const jiraFields = {jiraKey:'事件单号',startTime:'发生时间',level:'事件类型',sprojectKey:'系统',status:'状态',
  description:'描述','ip/microservice':'IP / 微服务',summary:'事件摘要',eventSource:'事件来源'};
const fields = computed(() => props.kind === 'maintenance'
  ? {informTitle:'通告标题',startTime:'维护开始',endTime:'维护结束',areaContent:'维护影响',informContent:'通告正文',
     informBy:'通告人',informDuty:'值班信息',contactBy:'联系方',informRemark:'备注',informId:'通告编号',
     createBy:'创建人',createTime:'创建时间',updateBy:'更新人',updateTime:'更新时间',status:'状态码',
     reviewStatus:'审核状态码',reviewer:'审核人',reviewComment:'审核意见'}
  : {eventId:'事件编号',createTime:'记录时间',eventLevel:'事件类别',eventContent:'事件标题',eventRectification:'事件说明'});
</script>

<template>
  <RightsDetails v-if="kind==='rights'" :module="module" />
  <section v-else class="handover-info-list" :aria-label="infoTitles[kind]+'明细'">
    <slot v-if="!detailUrl || loaded" />
    <p v-if="module.status!=='ok'" class="module-state unknown">{{ module.message }}<span v-if="!module.message.includes('待核实')">，待核实</span></p>
    <p v-else-if="error" role="alert" class="error-message">{{ error }} <button type="button" class="text-button" @click="retry++">重新读取明细</button></p>
    <p v-else-if="detailUrl && !loaded" role="status" class="muted">正在读取本版明细…</p>
    <p v-else-if="!rows.length" class="muted">本次无{{ infoTitles[kind] }}</p>
    <template v-else>
      <p class="muted">共 {{ rows.length }} 条，点开可查看详情。</p>
      <details v-for="(row,index) in rows" :key="index">
        <summary>{{ row.summary_line }}<small v-if="row.impact_preview">影响：{{ row.impact_preview }}</small></summary>
        <dl><template v-for="(label,key) in (kind==='alert_events' && row.jiraKey ? jiraFields : fields)" :key="key"><div v-if="row[key] || row[key]===0"><dt>{{ label }}</dt><dd><span v-if="key==='status' || key==='reviewStatus'" class="status-chip" :class="summaryTone(row[key])">{{ row[key] }}</span><template v-else>{{ row[key] }}</template></dd></div></template></dl>
      </details>
    </template>
  </section>
</template>

<style scoped>
.handover-info-list { min-width:0; }
.handover-info-list details { border-bottom:1px solid #dfe6ef; }
.handover-info-list summary { cursor:pointer; padding:18px 2px; font-size:14px; line-height:1.7; overflow-wrap:anywhere; }
.handover-info-list summary small { display:block; margin:4px 0 0 16px; color:#536b88; }
.handover-info-list dl { padding:6px 20px 24px; }
.handover-info-list dl div { display:grid; grid-template-columns:7em minmax(0,1fr); gap:18px; padding:10px 0; font-size:14px; line-height:1.8; }
.handover-info-list dt { color:#627791; }
.handover-info-list dd { margin:0; white-space:pre-wrap; overflow-wrap:anywhere; }
@media(max-width:650px) { .handover-info-list dl { padding-inline:4px; } .handover-info-list dl div { grid-template-columns:1fr; gap:4px; } }
</style>
