<script setup>
import {computed, onMounted, onBeforeUnmount, ref, watch} from 'vue';
import {
  LayoutDashboard, ClipboardCheck, NotebookTabs, BellOff, ChartNoAxesCombined, History, Settings2,
  PanelLeft, RefreshCw, CircleHelp, Sparkles, X, CalendarDays, CalendarCheck, BookOpen,
  MessagesSquare, ArrowUpRight, Menu, Database, ChevronRight
} from 'lucide-vue-next';
import {normalizeSupportUrl} from '../domain/support-links.js';
import {timeText} from '../domain/handover.js';

const props=defineProps({record:Object, options:Object, page:String, context:String, busy:Boolean, assistantOpen:Boolean});
const emit=defineEmits(['navigate','refresh','assistant','sources']);
const mini=ref(false), menu=ref(false), help=ref(false), helpArea=ref(null), helpTrigger=ref(null), toggle=ref(null), sidebar=ref(null);
const navigation=[
  {name:'值班工作', items:[
    ['work','交接工作台',LayoutDashboard],['check','接班核对',ClipboardCheck],
    ['issues','事项台账',NotebookTabs],['controls','告警屏蔽',BellOff],
  ]},
  {name:'分析与管理',items:[
    ['analytics','运维看板',ChartNoAxesCombined],['history','历史记录',History],['settings','平台设置',Settings2],
  ]},
];
const currentTitle=computed(()=>navigation.flatMap(g=>g.items).find(([key])=>key===props.page)?.[1]);
const currentRecord=computed(()=>props.record && ['work','check'].includes(props.page));
const historic=computed(()=>props.context==='history' && currentRecord.value);
const demo=computed(()=>(props.record?.runtime_mode || props.options?.runtime_mode)==='demo');
const channel=computed(()=>({simulated:'模拟推送',wecom:'企业微信','wecom-unconfigured':'推送待配置'})[props.record?.push_mode || props.options?.push_mode] || '正在读取');
const links=computed(()=>[
  ['duty_calendar_url','值班日历',CalendarDays],['duty_signin_url','值班签到',CalendarCheck],
  ['help_url','帮助指南',BookOpen],['feedback_url','问题反馈',MessagesSquare],
].map(([key,label,icon])=>({label,icon,url:normalizeSupportUrl(props.options?.[key])})));
const collectionClock=computed(()=>timeText(props.record?.snapshot?.fetched_at).split(' ').at(-1));
const mobile=()=>window.matchMedia('(max-width: 900px)').matches;
function closeMenu(){menu.value=false;toggle.value?.focus();}
function switchMenu() {
  if(mobile())menu.value=!menu.value;
  else mini.value=!mini.value;
}
function navigate(key) {
  if(menu.value)closeMenu();
  emit('navigate',key);
}
function dismiss(e) {if(!helpArea.value?.contains(e.target))help.value=false;}
function keydown(e) {
  if(e.key==='Escape') {
    if(menu.value)closeMenu();
    if(help.value) {help.value=false;helpTrigger.value?.focus();}
  }
  if(e.key==='Tab' && menu.value) {
    const items=Array.from(sidebar.value.querySelectorAll('button:not(:disabled)'));
    if(!items.length)return;
    if(e.shiftKey && document.activeElement===items[0]){e.preventDefault();items.at(-1).focus();}
    else if(!e.shiftKey && document.activeElement===items.at(-1)){e.preventDefault();items[0].focus();}
  }
}
function resize(){if(!mobile())menu.value=false;}
watch(menu,v=>{if(v)sidebar.value?.querySelector('button')?.focus();},{flush:'post'});
onMounted(()=>{document.addEventListener('pointerdown',dismiss);document.addEventListener('keydown',keydown);window.addEventListener('resize',resize);});
onBeforeUnmount(()=>{document.removeEventListener('pointerdown',dismiss);document.removeEventListener('keydown',keydown);window.removeEventListener('resize',resize);});
</script>

<template>
  <div class="ops-shell" :class="{'mini-nav':mini,'show-nav':menu}">
    <div v-if="menu" class="ops-veil" @click="closeMenu"></div>
    <aside ref="sidebar" class="ops-nav" aria-label="平台导航">
      <div class="ops-brand">
        <svg width="35" height="35" viewBox="0 0 36 36" fill="none" aria-hidden="true">
          <path d="M2 11.5 18 2l16 9.5-7.8 4.6L18 11.3 9.7 16z" fill="#8BD5FF"/>
          <path d="m2 11.5 7.7 4.6v8.3l8.3 4.8v5L2 25z" fill="#3D83FF"/>
          <path d="M34 11.5 18 20.9l-4.5-2.6v6.2L18 27l8.2-4.8v4.7L18 31.6v2.6l16-9.3z" fill="#70B6FF"/>
          <path d="m12.1 17.6 6-3.4 5.7 3.4-5.8 3.3z" fill="white"/>
        </svg>
        <span>OPS</span><strong>值班交接</strong>
        <button class="mobile-close" aria-label="关闭导航" @click="closeMenu"><X :size="19"/></button>
      </div>
      <nav aria-label="主要页面">
        <section v-for="group in navigation" :key="group.name">
          <h2>{{ group.name }}</h2>
          <button v-for="[key,label,icon] in group.items" :key="key" :disabled="busy"
            :aria-label="label" :title="label" :aria-current="(historic?'history':page)===key?'page':undefined"
            @click="navigate(key)">
            <component :is="icon" :size="19"/><span>{{ label }}</span>
            <i v-if="key==='check' && record?.phase==='PENDING_CONFIRM' && !historic" aria-label="待接班确认"></i>
          </button>
        </section>
      </nav>
      <footer>
        <div class="ops-mode" :title="channel">
          <span class="ops-mode-light" :class="{demo}"></span>
          <span>{{ options ? (demo?'演示环境':'生产环境') : '正在连接' }}</span>
          <small>V5.3</small>
        </div>
        <span class="ops-channel">{{ channel }}</span>
      </footer>
    </aside>
    <div class="ops-body" :inert="menu || undefined">
      <header class="ops-bar">
        <button ref="toggle" class="ops-ico-button" aria-label="展开或收起导航" @click="switchMenu">
          <PanelLeft class="desktop-toggle" :size="19"/><Menu class="mobile-toggle" :size="21"/>
        </button>
        <span class="bar-divider"></span>
        <h1><template v-if="historic">历史记录<ChevronRight :size="16"/></template>{{ currentTitle }}</h1>
        <span v-if="demo" class="ops-compact-mode">演示</span>
        <div class="ops-bar-actions">
          <template v-if="currentRecord">
            <button class="ops-source" aria-label="查看数据来源、采集时间和流程记录" :title="'采集于 '+timeText(record.snapshot?.fetched_at)+'，查看数据来源与流程记录'" :disabled="busy" @click="emit('sources')">
              <Database :size="15"/><span>采集于 {{ collectionClock }}</span>
            </button>
            <button v-if="!historic && page==='work'" class="ops-refresh" :disabled="busy" aria-label="刷新数据" title="重新采集本班数据" @click="emit('refresh')">
              <RefreshCw :size="15"/><span>刷新数据</span>
            </button>
            <span class="bar-divider"></span>
          </template>
          <div ref="helpArea" class="ops-help">
            <button ref="helpTrigger" class="ops-ico-button" title="值班工具与帮助" aria-label="值班工具与帮助" :aria-expanded="help" @click="help=!help"><CircleHelp :size="20"/></button>
            <div v-if="help" class="ops-menu">
              <component v-for="link in links" :is="link.url?'a':'button'" :key="link.label" :disabled="!link.url"
                :href="link.url || undefined" target="_blank" rel="noopener noreferrer" @click="help=false">
                <component :is="link.icon" :size="16"/>{{link.label}}
                <ArrowUpRight v-if="link.url" :size="14"/><small v-else>暂未配置</small>
              </component>
            </div>
          </div>
          <button class="ops-assistant" aria-controls="ops-ai-panel" :aria-expanded="assistantOpen" aria-label="值班助手" @click="emit('assistant',$event.currentTarget)"><Sparkles :size="17"/><span>值班助手</span></button>
        </div>
        <div v-if="busy" class="ops-busy" role="status"><span>正在处理</span></div>
      </header>
      <slot/>
    </div>
  </div>
</template>
