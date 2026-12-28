<script setup>
import {computed, onBeforeUnmount, onMounted, ref, watch} from 'vue';
import RolePair from './RolePair.vue';
import CollectionAction from './CollectionAction.vue';
import D from '../domain/ops-data.js';

const props=defineProps({record:Object,model:Object,day:String,shift:String,handover:String,context:String,page:String,editable:Boolean,busy:Boolean});
const emit=defineEmits(['pick','direction','recollect','current']);
const root=ref(null),trigger=ref(null),open=ref(false),pinned=ref(false);
const title=computed(()=>(props.context==='current'?'本次交接':props.context==='test'?'联调测试':'历史记录')+' · '+D.handoverName(props.shift));
const outgoingName=computed(()=>D.rolePerson(props.model?.duty,'outgoing').name);
const incomingName=computed(()=>D.rolePerson(props.model?.duty,'incoming').name);
let closeTimer;
function show() { clearTimeout(closeTimer);open.value=true; }
function enter(event) { if(event.pointerType==='mouse')show(); }
function leave() {
  clearTimeout(closeTimer);
  closeTimer=setTimeout(()=>{if(!pinned.value && !root.value?.contains(document.activeElement))open.value=false;},180);
}
function close(restoreFocus=false) {
  clearTimeout(closeTimer);pinned.value=false;
  if(restoreFocus)trigger.value?.focus();
  open.value=false;
}
function toggle() { if(pinned.value)close();else {pinned.value=true;show();} }
function blur(event) { if(!root.value?.contains(event.relatedTarget))close(); }
function outside(event) { if(!root.value?.contains(event.target))close(); }
watch(()=>[props.record?.id,props.page],()=>close());
onMounted(()=>document.addEventListener('pointerdown',outside));
onBeforeUnmount(()=>{clearTimeout(closeTimer);document.removeEventListener('pointerdown',outside);});
</script>

<template>
  <div class="handover-toolbar">
    <div ref="root" class="handover-disclosure" @pointerenter="enter" @pointerleave="leave" @focusin="show" @focusout="blur" @keydown.esc.stop.prevent="close(true)">
      <button ref="trigger" type="button" class="handover-trigger" :class="{expanded:open}" :aria-expanded="open" aria-controls="handover-controls" aria-label="查看交接班次与人员" title="悬停查看，点击固定展开" @click="toggle">
        <time>{{ record.handover_date || day }}</time><strong>{{ context==='current'?'':context==='test'?'测试 · ':'历史 · ' }}{{ D.handoverName(shift) }}</strong>
        <span class="trigger-people" :title="'交班人：'+outgoingName+' → 接班人：'+incomingName">{{ outgoingName }} → {{ incomingName }}</span>
        <svg viewBox="0 0 16 16" aria-hidden="true"><path d="m4 6 4 4 4-4" /></svg>
      </button>
      <section v-show="open" id="handover-controls" class="handover-popover" aria-label="交接班次与人员">
        <header><div><h1>{{ title }}</h1><p>{{ shift==='N'?'前一日晚班 → 当日白班':'当日白班 → 当日晚班' }}</p></div><button type="button" class="handover-close" aria-label="收起交接工具栏" @click="close(true)">×</button></header>
        <div class="handover-direction">
          <time>{{ record.handover_date || day }}</time>
          <div v-if="context==='current'" class="segmented" aria-label="交接时点"><button :aria-pressed="handover==='morning'" :class="{selected:handover==='morning'}" :disabled="busy" @click="emit('direction','morning')">早上交接</button><button :aria-pressed="handover==='evening'" :class="{selected:handover==='evening'}" :disabled="busy" @click="emit('direction','evening')">晚上交接</button></div>
          <button v-else type="button" class="text-button" :disabled="busy" @click="emit('current')">返回本次交接</button>
        </div>
        <RolePair inline :model="model" :editable="editable && page==='work'" @pick="(role,key)=>emit('pick',role,key)" />
        <CollectionAction :snapshot="record.snapshot" read-only />
        <p class="handover-mode">{{ D.modeLabel(model.runtimeMode) }} · {{ record.push_mode==='simulated'?'模拟推送':record.push_mode==='wecom'?'企业微信':'推送待配置' }}</p>
      </section>
    </div>
    <CollectionAction v-if="page==='work' && context!=='history'" compact :snapshot="record.snapshot" :busy="busy" @recollect="emit('recollect')" />
  </div>
</template>

<style scoped>
.handover-toolbar{display:flex;align-items:center;gap:8px;margin-left:auto;min-width:0}
.handover-disclosure{position:relative;min-width:0}
.handover-trigger{display:flex;align-items:center;gap:9px;min-height:34px;padding:6px 10px;border:1px solid #ffffff28;border-radius:7px;background:#ffffff09;color:#eef4fd;white-space:nowrap}
.handover-trigger time{font-size:11px;color:#bccbe0;font-variant-numeric:tabular-nums}.handover-trigger strong{font-size:12px;font-weight:600}.trigger-people{font-size:11px;color:#d6e5f8;background:#ffffff14;border-radius:999px;padding:1px 8px;max-width:150px;overflow:hidden;text-overflow:ellipsis}.handover-trigger svg{width:13px;height:13px;fill:none;stroke:#a6bbd7;stroke-width:1.6;transition:transform .15s}
.handover-trigger:hover,.handover-trigger.expanded{background:#ffffff15;border-color:#8faed36b}.handover-trigger.expanded svg{transform:rotate(180deg)}.handover-trigger:focus-visible{outline:2px solid #a9ceff;outline-offset:3px}
.handover-popover{position:absolute;z-index:40;top:calc(100% + 9px);right:0;width:390px;max-width:calc(var(--app-viewport-width) - 24px);padding:16px 18px;border:1px solid #cedbed;border-radius:10px;background:#fff;color:#294568;box-shadow:0 12px 28px #10233e29}
.handover-popover::before{content:'';position:absolute;top:-10px;left:0;right:0;height:10px}
.handover-popover>header{display:flex;align-items:flex-start;justify-content:space-between;gap:12px}.handover-popover h1{font-size:15px;line-height:1.5;margin:0}.handover-popover p{font-size:11px;color:#8190a5;margin:3px 0 0}.handover-close{border:0;background:none;padding:0 3px;color:#7b8ca3;font-size:23px;line-height:1}
.handover-direction{display:flex;align-items:center;justify-content:space-between;gap:12px;padding:13px 0;border-bottom:1px solid #e7edf5;margin-bottom:13px}.handover-direction time{font-size:12px;color:#6a809d}.handover-direction .segmented button{font-size:12px;padding:6px 10px}.handover-direction .segmented .selected{color:#345f9f}
.handover-popover>.collection-action{justify-content:flex-start;border-top:1px solid #e7edf5;margin-top:14px;padding-top:12px}.handover-popover :deep(.collection-status){align-items:flex-start}.handover-popover :deep(.collection-time){justify-content:flex-start}
.handover-popover .handover-mode{margin-top:8px;color:#8493a8;font-size:10px}
.handover-toolbar>:deep(.collection-action.compact){width:auto}.handover-toolbar>:deep(.compact .collection-refresh){min-width:64px;min-height:34px;padding:6px 10px;font-size:12px;border-radius:7px;box-shadow:none}.handover-toolbar>:deep(.compact .collection-refresh svg){width:16px;height:16px}
@media(max-width:1100px){.handover-popover{right:0}}
@media(max-width:650px){.handover-toolbar{width:100%;justify-content:space-between;order:3;margin-left:0}.handover-disclosure{flex:1}.handover-trigger{width:100%;justify-content:space-between}.handover-popover{left:0;right:auto;width:calc(var(--app-viewport-width) - 28px);max-height:calc(var(--app-viewport-height) - 190px);overflow:auto;overscroll-behavior:contain}.handover-direction{flex-wrap:wrap}}
@media(prefers-reduced-motion:reduce){.handover-trigger svg{transition:none}}
</style>
