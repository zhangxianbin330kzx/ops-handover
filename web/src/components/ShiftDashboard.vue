<script setup>
import {computed, ref, watch} from 'vue';
import {
  TriangleAlert, ClipboardList, BellOff, GitPullRequest, ChevronRight, CircleCheck,
  Plus, Sparkles, Flag, ListTodo, Radio, KeyRound, Megaphone, Layers
} from 'lucide-vue-next';
import {shiftOverview, focusList, reasonGroups, impactFilters} from '../domain/shift-overview.js';
import {infoTitles} from '../domain/handover-info.js';
import D from '../domain/ops-data.js';
import ShiftMonitor from './ShiftMonitor.vue';

const props=defineProps({record:Object,model:Object,busy:Boolean,editable:Boolean,missing:Array,failures:Array,preparing:Boolean,history:Boolean});
const emit=defineEmits(['action']);
const act=(kind,value)=>emit('action',kind,value);
const overview=computed(()=>shiftOverview(props.record,props.model.supplemental));
const states=computed(()=>overview.value.states);
const changes=computed(()=>overview.value.changes);
const totals=computed(()=>overview.value.totals);
const todos=computed(()=>overview.value.todos);
const reasons=computed(()=>reasonGroups(props.missing));
const totalReasons=computed(()=>props.record.exception_gate_active===false?0:props.record.exception_items?.length||0);
const metrics=computed(()=>overview.value.metrics.map(item=>{
  if(item.key!=='exceptions')return item;
  const count=props.missing.length, total=totalReasons.value;
  return {...item,label:props.preparing?'待补异常原因':'异常原因',value:props.preparing?count:total,
    meta:props.preparing && count?reasons.value.map(g=>[g.label,g.count]):[],
    empty:total?('已填写 '+(total-count)+' / '+total):props.failures.length?'采集待核实':'暂无需填写项'};
}));
const metricIcons={exceptions:TriangleAlert,changes:GitPullRequest,todos:ClipboardList,controls:BellOff};
const focus=computed(()=>focusList(props.record,overview.value,props.missing,props.failures,props.preparing));
const requiredOnly=ref(false);
const shown=computed(()=>requiredOnly.value?focus.value.filter(x=>x.required):focus.value);
watch(()=>props.record.id,()=>{requiredOnly.value=false;});
const infoIcons={maintenance:Megaphone,alert_events:Radio,rights:KeyRound};
const supplementalKeys=computed(()=>['alert_events','maintenance','rights'].filter(key=>states.value[key]));
function countInfo(key) {
  const s=states.value[key];
  if(s.status!=='ok')return D.statusLabel(s.status);
  return (key==='rights'?s.data.orders.length:(s.row_count??s.data.length))+(key==='rights'?' 单':' 条');
}
function excerpt(key){
  const s=states.value[key];
  if(s.status!=='ok')return s.message;
  if(key==='rights')return Object.entries(s.data.systems).filter(([,n])=>n>0).map(([k,n])=>k+' × '+n).join('，')||'暂无高权工单';
  const row=s.data[0];
  return row?[row.preview_system,row.preview_title||row.summary_line,row.preview_status].filter(Boolean).join(' · '):'本班暂无'+infoTitles[key];
}
function openMetric(key){
  if(key==='exceptions')return props.preparing?act('preflight'):act('open','report');
  if(key==='controls')return act('controls');
  if(key==='changes' && totals.value)return act('bucket','unfinished');
  act('open',key);
}
</script>

<template>
  <div class="ops-metrics" aria-label="本班概况">
    <button v-for="metric in metrics" :key="metric.key" class="ops-card ops-metric" :class="[metric.key,{clear:metric.value===0 && !failures.length}]" :disabled="busy" @click="openMetric(metric.key)">
      <span class="metric-glyph"><component :is="metric.key==='exceptions' && !metric.value && !failures.length?CircleCheck:metricIcons[metric.key]" :size="23"/></span>
      <span class="metric-data">
        <span class="metric-name">{{metric.label}}<ChevronRight :size="14"/></span>
        <strong>{{metric.value??'—'}}</strong>
      </span>
      <span class="metric-caption">
        <span v-for="[name,n] in metric.meta" :key="name">{{name}} <b :class="{warn:n>0 && ['紧急','已超期'].includes(name)}">{{n??'—'}}</b></span>
        <span v-if="!metric.meta.length">{{metric.empty||'未提供统计'}}</span>
      </span>
    </button>
  </div>
  <div class="ops-columns">
    <ShiftMonitor :key="record.id" :overview="overview" :record="record" :missing="missing" :busy="busy" :editable="editable"
      @open="act('open',$event)" @reasons="act('reasons',$event)" @retry="act('retry',$event)"/>
    <section class="ops-card focus-card">
      <header class="ops-heading">
        <h2><Flag/>交接重点<span class="ops-count">{{focus.length}}</span></h2>
        <label v-if="preparing" class="ops-toggle"><input type="checkbox" v-model="requiredOnly"><span></span>仅看必填</label>
      </header>
      <div v-if="preparing" class="reason-meter">
        <div><span>异常原因填写进度</span><b>{{totalReasons-missing.length}}<span> / {{totalReasons}}</span></b></div>
        <progress v-if="totalReasons" :value="totalReasons-missing.length" :max="totalReasons" aria-label="已填写的异常原因"></progress>
        <small v-else>{{failures.length?'部分采集待核实':'本班暂无必填异常原因'}}</small>
      </div>
      <div v-else class="reason-meter">
        <div><span>{{history?'历史核对记录':'接班核对进度'}}</span><b>{{record.summary.checked}}<span> / {{record.summary.total}}</span></b></div>
        <progress :value="record.summary.checked" :max="record.summary.total||1" aria-label="接班核对进度"></progress>
      </div>
      <div class="focus-list">
        <button v-for="item in shown" :key="item.key" class="focus-row" :disabled="busy" @click="act(item.action,item.value)">
          <span class="ops-tag" :class="{red:item.required || item.tag==='超期',gold:!item.required && item.tag!=='超期'}">{{item.tag}}</span>
          <span class="focus-copy"><b>{{item.title}}</b><small :title="item.detail">{{item.detail}}</small></span>
          <span class="ops-link">{{item.label}}<ChevronRight/></span>
        </button>
        <div v-if="!shown.length" class="ops-blank"><CircleCheck/>{{requiredOnly?'已完成所有必填项':'暂无需要跟进的交接重点'}}</div>
      </div>
    </section>
    <section v-if="states.changes" class="ops-card ops-changes">
      <header class="ops-heading">
        <h2><GitPullRequest/>变更与发布<span v-if="changes" class="ops-count">{{changes.total}}</span></h2>
        <div><button v-if="changes?.total" class="ops-link ai-summary" @click="act('ai')"><Sparkles/>AI 汇总</button>
        <button class="ops-link" @click="act('open','changes')">全部变更<ChevronRight/></button></div>
      </header>
      <div v-if="states.changes.status!=='ok'" class="ops-blank">{{states.changes.message}}<button v-if="editable" class="ops-link" @click="act('retry','changes')">重试此模块</button></div>
      <div v-else-if="!totals" class="ops-blank">{{overview.count('changes')?'该版本未提供进度统计，请查看全部变更':'本班暂无变更'}}</div>
      <div v-else class="ops-change-body">
        <div class="ops-change-meta">
          <b>变更 {{ totals.change_count }} · 发布 {{ totals.release_count }}</b>
          <span>原子任务已完成 {{ totals.atom_done }} / {{ totals.atom_total }}</span>
        </div>
        <div class="ops-dist" aria-label="执行进度分布">
          <span v-for="key in ['completed_count','in_progress_count','not_started_count','rolled_back_count']" :key="key" :class="key" :style="{flex:totals[key]||0}"></span>
        </div>
        <div class="ops-legend">
          <span>已完成 {{totals.completed_count}}</span><span>执行中 {{totals.in_progress_count}}</span><span>未开始 {{totals.not_started_count}}</span><span v-if="totals.rolled_back_count">已回滚 {{totals.rolled_back_count}}</span>
        </div>
        <div class="ops-impact">
          <button v-for="[key,label] in impactFilters.filter(([k])=>totals[k+'_count']>0)" :key="key" @click="act('impact',key)">{{label}} <b>{{totals[key+'_count']}}</b></button>
        </div>
        <div class="ops-core-grid">
          <button v-for="sys in changes.core_systems" :key="sys.system" :class="{idle:!sys.total_orders}" @click="act('system',sys.system)">
            <b>{{sys.system}} <i v-if="sys.risk_blocked_count" :title="sys.risk_blocked_count+' 单阻塞或延期'" aria-label="有阻塞或延期">!</i></b><span>变 {{sys.change_count}} · 发 {{sys.release_count}}</span>
          </button>
        </div>
        <small class="ops-window">{{states.changes.time_window?.label}}</small>
      </div>
    </section>
    <section class="ops-card ops-todos">
      <header class="ops-heading"><h2><ListTodo/>值班待办<span v-if="todos" class="ops-count">{{todos.record_total}}</span></h2>
        <div><button v-if="editable" class="ops-link" :disabled="busy" @click="act('add')"><Plus/>补充待办</button>
        <button class="ops-link" @click="act('open','todos')">全部待办<ChevronRight/></button></div>
      </header>
      <div v-if="!todos" class="ops-blank">{{states.todos.message}}<button v-if="editable" class="ops-link" @click="act('retry','todos')">重试此模块</button></div>
      <div v-else-if="!todos.preview?.length" class="ops-blank">{{todos.record_total?'请打开全部待办查看明细':'本班暂无待办'}}</div>
      <button v-for="row in todos?.preview?.slice(0,3)" :key="row.id" class="ops-todo-entry" @click="act('open','todos')">
        <b><span v-if="row.urgency" class="ops-tag" :class="row.urgency==='紧急'?'red':'gold'">{{row.urgency}}</span>{{row.title}}</b>
        <span :title="row.detail">{{row.detail}}</span>
        <small>{{[row.system,row.owner,row.status].filter(v=>v && v!=='未提供').join(' · ')}}</small>
      </button>
      <small class="ops-window">{{states.todos.time_window?.label}}</small>
    </section>
  </div>
  <div class="ops-info">
    <section class="ops-card" v-for="key in supplementalKeys" :key="key">
      <button @click="act('open',key)">
        <span class="ops-heading"><b><component :is="infoIcons[key]"/>{{infoTitles[key]}}</b><span class="ops-link">{{countInfo(key)}}<ChevronRight/></span></span>
        <span :title="excerpt(key)">{{excerpt(key)}}</span>
        <small class="ops-window">{{states[key].time_window?.label}}</small>
      </button>
      <button v-if="editable && states[key].status!=='ok'" class="ops-link" @click="act('retry',key)">重试此模块</button>
    </section>
  </div>
  <footer class="ops-dashboard-footer">
    <span>记录版本 V{{record.revision}} <template v-if="record.round"> · 第 {{record.round}} 轮</template></span>
    <button class="ops-link" @click="act('open','about')">数据来源与流程记录</button>
    <button class="ops-link" @click="act('all')"><Layers/>展开全部模块</button>
  </footer>
</template>
