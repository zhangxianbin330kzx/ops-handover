<script setup>
import {computed, ref, watch} from 'vue';
import {Activity, ChevronRight, CircleAlert, CircleCheck, RotateCw} from 'lucide-vue-next';
import {request} from '../api.js';
import D from '../domain/ops-data.js';
import TrafficMatrix from './TrafficMatrix.vue';

const props=defineProps({record:Object, overview:Object, missing:Array, busy:Boolean, editable:Boolean});
const emit=defineEmits(['open','retry','reasons']);
const selected=ref('online'), rows=ref([]), error=ref(''), loading=ref(false), reload=ref(0);
const tabs=computed(()=>{
  const {states,batch,count}=props.overview;
  return [
    ['online','交易流量',states.online.data?.length,false],
    ['batch','批次监控',batch?.abnormalCount,true],
    ['inspection','北极星巡检',count('inspection'),true],
    ['alerts','告警监控',count('alerts'),props.missing.some(row=>row.group==='alerts')],
  ].map(([key,label,total,risk])=>({key,label,total,risk:risk && total>0,failed:states[key].status!=='ok'}));
});
const source=computed(()=>props.overview.states[selected.value]);
const pending=computed(()=>props.missing.filter(row=>row.group===selected.value).length);
const batch=computed(()=>props.overview.batch);
const count=computed(()=>props.overview.count(selected.value));
const systems=computed(()=>source.value.data||[]);
watch([selected,()=>props.record.id,()=>props.record.revision,()=>source.value.status,reload],async([key,id,revision,status],_,onCleanup)=>{
  let current=true; onCleanup(()=>{current=false;});
  rows.value=[];error.value='';loading.value=false;
  if(!['inspection','alerts'].includes(key) || status!=='ok' || !count.value)return;
  loading.value=true;
  try{
    const params=new URLSearchParams({group:key,revision,sort:'attention'});
    const data=await request('/handovers/'+encodeURIComponent(id)+'/items?'+params);
    if(current)rows.value=data.items.slice(0,5);
  } catch(e){if(current)error.value=e.message;}
  finally{if(current)loading.value=false;}
});
</script>

<template>
  <section class="ops-card monitor-card" aria-label="运行监测">
    <header class="ops-heading">
      <h2><Activity/>运行监测</h2>
      <button class="ops-link" @click="emit('open',selected)">查看详情<ChevronRight/></button>
    </header>
    <div class="monitor-tabs" role="group" aria-label="监测类型">
      <button v-for="tab in tabs" :key="tab.key" :aria-pressed="tab.key===selected" @click="selected=tab.key">
        {{ tab.label }}<small v-if="tab.failed" class="danger" aria-label="状态待核实">!</small>
        <small v-else-if="tab.total!=null" :class="{danger:tab.risk}" :title="tab.key==='batch'?'异常分组数':'记录数'">{{tab.total}}</small>
      </button>
    </div>
    <div v-if="source.status!=='ok'" class="ops-blank">
      <CircleAlert/><strong>{{ D.statusLabel(source.status) }}</strong>{{source.message}}
      <button v-if="editable" class="ops-btn" :disabled="busy" @click="emit('retry',selected)"><RotateCw :size="15"/>重试此模块</button>
    </div>
    <template v-else-if="selected==='online'">
      <TrafficMatrix :rows="systems" :visible-rows="6"/>
    </template>
    <div v-else class="monitor-detail">
      <div v-if="source.time_window?.label" class="monitor-time">{{ source.time_window.label }}</div>
      <template v-if="selected==='batch' && batch">
        <div class="monitor-summary">
          <strong>{{ batch.remaining }} 个批次未完成</strong><span>已完成 {{batch.completedCount}} / {{batch.groupCount}} 组</span><span>涉及忽略 {{batch.ignoredCount}} 组</span>
        </div>
        <div class="monitor-table">
          <div class="batch-line table-label"><span>系统</span><span>机房</span><span>剩余批次</span><span>状态</span></div>
          <button v-for="(row,i) in batch.rows.slice(0,6)" :key="i" class="batch-line" @click="emit('open','batch')">
            <b>{{row.system}}</b><span>{{row.region}}</span><span>{{row.job_remains}}</span>
            <span :class="row.is_abnormal?'danger':''">{{row.is_abnormal?'有异常':row.completionLabel}}</span>
          </button>
        </div>
      </template>
      <p v-else-if="selected==='batch'">{{source.data?.summary}}</p>
      <div v-else-if="loading" class="ops-blank">正在读取明细…</div>
      <div v-else-if="error" class="ops-blank" role="alert">{{error}}<button class="ops-link" @click="reload++">重新加载</button></div>
      <div v-else-if="!count" class="ops-blank"><CircleCheck/>{{selected==='alerts'?'本班暂无告警':'本次未发现巡检异常'}}</div>
      <template v-else>
        <div class="monitor-summary">
          <strong>共 {{count}} 条记录</strong>
          <span v-for="(n,status) in record.summary.groups[selected].status_counts" :key="status">{{status}} {{n}}</span>
        </div>
        <button v-for="row in rows" :key="row.id" class="monitor-row" @click="emit('open',selected)">
          <span><b>{{row.title}}</b><small>{{row.detail}}</small></span><ChevronRight :size="16"/>
        </button>
      </template>
      <footer class="monitor-foot">
        <button v-if="pending && editable" class="ops-link" @click="emit('reasons',selected)">填写 {{pending}} 项异常原因<ChevronRight/></button>
        <button class="ops-link" @click="emit('open',selected)">查看全部明细<ChevronRight/></button>
      </footer>
    </div>
  </section>
</template>
