<script setup>
import {computed, defineAsyncComponent, onBeforeUnmount, onMounted, ref, watch} from 'vue';
import {
  ChevronDown, ArrowRight, Send, BookOpenCheck, GitCompareArrows,
  Image, MessageSquareText, FileChartColumn, Mic, Database, FlaskConical, Check, Sun, Moon
} from 'lucide-vue-next';
const RolePair=defineAsyncComponent(()=>import('./RolePair.vue'));
import D from '../domain/ops-data.js';

const props=defineProps({record:Object,model:Object,context:String,page:String,busy:Boolean,editable:Boolean,canTest:Boolean,diffExpanded:Boolean});
const emit=defineEmits(['direction','pick','preview','open','diff','primary','demo','current','work']);
const root=ref(null), menu=ref(''), personButton=ref(null), trigger=ref(null);
const morning=computed(()=>props.record.handover==='morning');
const phaseLabel=computed(()=>({
  DRAFT:'待发起', READY:'待推送', PENDING_CONFIRM:'待接班', REJECTED:'已退回',
  CONFIRMED:'已确认', CONFIRMED_WITH_NOTE:'带批注确认'
})[props.record.phase] || props.record.phase_label);
const history=computed(()=>props.context==='history');
const isWork=computed(()=>props.page==='work');
const people=computed(()=>['outgoing','incoming'].map((role,i)=>({
  ...D.rolePerson(props.model.duty,role), role, label:i?'接班人':'交班人',
  shift:Boolean(i)===morning.value?'白班':'晚班',
})));
const dateLabel=computed(()=>{
  const value=new Date(props.record.handover_date+'T12:00:00+08:00');
  return Number.isNaN(value.getTime())?props.record.handover_date:value.toLocaleDateString('zh-CN',{year:'numeric',month:'long',day:'numeric',timeZone:'Asia/Shanghai'})+'  周'+'日一二三四五六'[value.getUTCDay()];
});
const completed=computed(()=>['CONFIRMED','CONFIRMED_WITH_NOTE'].includes(props.record.phase));
const actionLabel=computed(()=>{
  if(!isWork.value)return '返回概览';
  if(history.value)return '核对结果';
  return ({PENDING_CONFIRM:'接班核对',REJECTED:'重新交班',READY:'继续交班'})[props.record.phase] || (completed.value?'交接结果':'发起交班');
});
function show(kind,el){trigger.value=el;menu.value=menu.value===kind?'':kind;}
function close(restore=false){menu.value='';if(restore)trigger.value?.focus();}
function dispatch(kind,arg) {close(true);emit(kind,arg);}
function outside(e){if(!root.value?.contains(e.target))close();}
function roster(){if(personButton.value){show('people',personButton.value);personButton.value.focus();}}
defineExpose({roster});
watch(()=>[props.record.id,props.page],()=>close());
onMounted(()=>document.addEventListener('pointerdown',outside));
onBeforeUnmount(()=>document.removeEventListener('pointerdown',outside));
</script>

<template>
  <section ref="root" class="shift-banner ops-card" aria-label="班次与交接人员" @keydown.esc="close(true)">
    <div class="shift-view" :class="{evening:!morning}">
      <svg aria-hidden="true" class="shift-landscape" viewBox="0 0 355 136" preserveAspectRatio="none">
        <defs>
          <linearGradient id="shift-sky" x2="0" y2="1">
            <stop stop-color="var(--sky)"/><stop offset=".7" stop-color="var(--horizon)"/><stop offset="1" stop-color="white"/>
          </linearGradient>
          <linearGradient id="shift-fade"><stop offset=".72" stop-color="white" stop-opacity="0"/><stop offset="1" stop-color="white"/></linearGradient>
          <linearGradient id="shift-sun" x1=".5" x2=".5" y2="1"><stop stop-color="#ffac45"/><stop offset="1" stop-color="#ffe1a6"/></linearGradient>
          <radialGradient id="dawn"><stop stop-color="#fff2d4"/><stop offset="1" stop-color="#fff3da" stop-opacity="0"/></radialGradient>
        </defs>
        <path d="M0 0h355v136H0z" fill="url(#shift-sky)"/>
        <g v-if="morning">
          <circle cx="215" cy="69" r="67" fill="url(#dawn)"/>
          <circle cx="215" cy="69" r="27" fill="url(#shift-sun)"/>
          <path d="M184 62h22m-13 5h23m13 8h20M253 42h31m-18 5h33" stroke="#fff" stroke-width="2.5" opacity=".65" stroke-linecap="round"/>
          <path d="M174 31q4-1 6 3 2-5 7-5m59 0q3-1 5 2 1-3 5-3" stroke="#689ad2" stroke-width="1.3" stroke-linecap="round" fill="none"/>
        </g>
        <g v-else fill="#fff">
          <path d="M220 28a25 25 0 1 0 28 31 24 24 0 0 1-28-31Z"/>
          <path d="m182 32 2 5 5 2-5 1-2 5-2-5-5-1 5-2zm81 18 1 4 4 1-4 1-1 4-1-4-4-1 4-1z"/>
          <circle v-for="n in 18" :key="n" :cx="146+n*47%147" :cy="10+n*33%65" r="1.3"/>
        </g>
        <path d="M0 115 45 110 65 112 130 95 140 96 173 83 184 85 200 80 211 83 238 69 250 73 281 53 320 78 355 54V136H0Z" fill="var(--mountain-far)"/>
        <path d="M0 103 22 105 49 118 96 111 163 95 195 102 237 85 258 89 301 63 355 88V136H0Z" fill="var(--mountain-mid)"/>
        <path d="M0 127 45 121 67 124 118 116 145 119 217 100 233 101 275 83 299 86 355 55V136H0Z" fill="var(--mountain-near)"/>
        <path d="M128 136q84-28 174-27t60 27z" fill="#fff" opacity=".45"/>
        <path d="M0 0h355v136H0z" fill="url(#shift-fade)"/>
      </svg>
      <div class="shift-title">
        <button v-if="context==='current'" aria-label="切换交接班次" :aria-expanded="menu==='shift'" :disabled="busy" @click="show('shift',$event.currentTarget)">
          {{ morning?'早班交接':'晚班交接' }}<ChevronDown :size="18"/>
        </button>
        <strong v-else>{{ morning?'早班交接':'晚班交接' }}</strong>
        <span class="shift-phase" :class="{done:completed,returned:record.phase==='REJECTED'}" :title="record.phase_label" :aria-label="record.phase_label">{{ phaseLabel }}</span>
      </div>
      <time :datetime="record.handover_date">{{ dateLabel }}</time>
      <div v-if="menu==='shift'" class="ops-menu shift-choices">
        <button v-for="([value,label],index) in [['morning','早班交接'],['evening','晚班交接']]" :key="value" @click="dispatch('direction',value)">
          <component :is="index?Moon:Sun" :size="17"/>{{label}}<small>{{index?'白班 → 晚班':'晚班 → 白班'}}</small>
          <Check v-if="record.handover===value" :size="16"/>
        </button>
      </div>
    </div>
    <div class="shift-roster">
      <button ref="personButton" class="shift-persons" aria-label="查看或选择交接人员" :aria-expanded="menu==='people'" @click="show('people',$event.currentTarget)">
        <template v-for="(person,i) in people" :key="person.role">
          <span v-if="i" class="shift-arrow" aria-hidden="true"><ArrowRight :size="22"/></span>
          <span class="shift-person" :title="person.source">
            <span class="ops-avatar" :class="[person.role,person.kind]" aria-hidden="true">{{person.kind==='ok'?person.name.slice(0,1):'?'}}</span>
            <span><small>{{person.label}} · {{person.shift}}</small><strong>{{ person.name }}<ChevronDown v-if="editable && isWork" :size="13"/></strong></span>
          </span>
        </template>
      </button>
      <div v-if="menu==='people'" class="ops-menu shift-people-menu">
        <RolePair inline :model="model" :editable="editable && isWork" @pick="(role,key)=>emit('pick',role,key)" />
      </div>
    </div>
    <div class="shift-actions">
      <button v-if="isWork" class="ops-btn quiet compare-btn" :class="{pressed:diffExpanded}" :aria-expanded="diffExpanded" :disabled="busy" @click="dispatch('diff')"><GitCompareArrows :size="16"/>跨班对比</button>
      <div class="brief-trigger">
        <button class="ops-btn" :disabled="busy" :aria-expanded="menu==='brief'" @click="show('brief',$event.currentTarget)"><FileChartColumn :size="16"/>交接简报<ChevronDown :size="14"/></button>
        <div v-if="menu==='brief'" class="ops-menu brief-menu">
          <button @click="dispatch('open','briefing')"><Mic :size="16"/>30 秒口播摘要</button>
          <button @click="dispatch('preview','brief')"><Image :size="16"/>预览图片</button>
          <button @click="dispatch('preview','notice')"><MessageSquareText :size="16"/>预览文字</button>
          <button @click="dispatch('open','report')"><FileChartColumn :size="16"/>完整交接报表</button>
          <hr/>
          <button @click="dispatch('open','about')"><Database :size="16"/>数据来源与流程记录</button>
          <button v-if="canTest" @click="dispatch('demo')"><FlaskConical :size="16"/>新建测试交接</button>
        </div>
      </div>
      <button class="ops-btn accent" :disabled="busy" @click="dispatch(isWork?'primary':'work')"><component :is="isWork && !completed && !history && record.phase!=='PENDING_CONFIRM'?Send:BookOpenCheck" :size="16"/>{{actionLabel}}</button>
    </div>
  </section>
</template>
