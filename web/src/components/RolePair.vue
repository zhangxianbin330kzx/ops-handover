<script setup>
import {computed, ref, onMounted, onBeforeUnmount} from 'vue';
import {ArrowDown, Right, User, Close} from '@element-plus/icons-vue';
import {ElOption, ElSelect} from 'element-plus/es/components/select/index.mjs';
import 'element-plus/es/components/select/style/css.mjs';
import D from '../domain/ops-data.js';

const props = defineProps({model:Object, editable:Boolean, inline:Boolean});
const emit = defineEmits(['pick']);
const sides = computed(() => ['outgoing','incoming'].map(role => {
  const person=D.rolePerson(props.model.duty,role), options=D.roleOptions(props.model.duty,role);
  const canPick=props.editable && (options.length>1 || (options.length===1 && person.kind==='pending'));
  return {role,label:role==='outgoing'?'交班人':'接班人',person,options,canPick};
}));
const root=ref(null), trigger=ref(null), open=ref(false), pinned=ref(false);
let closeTimer;
function show() { clearTimeout(closeTimer); open.value=true; }
function enter(event) { if(event.pointerType==='mouse')show(); }
function leave() {
  clearTimeout(closeTimer);
  closeTimer=setTimeout(()=>{
    if(!pinned.value && !root.value?.contains(document.activeElement))open.value=false;
  },180);
}
function close(restoreFocus=false) {
  clearTimeout(closeTimer);pinned.value=false;
  if(restoreFocus)trigger.value?.focus();
  open.value=false;
}
function toggle() { if(pinned.value)close();else {pinned.value=true;show();} }
function blur(event) { if(!root.value?.contains(event.relatedTarget))close(); }
function outside(event) { if(!root.value?.contains(event.target))close(); }
function dismiss(event) { if(!props.inline){event.stopPropagation();event.preventDefault();close(true);} }
onMounted(()=>document.addEventListener('pointerdown',outside));
onBeforeUnmount(()=>{clearTimeout(closeTimer);document.removeEventListener('pointerdown',outside);});
</script>

<template>
  <div ref="root" class="roster-disclosure" :class="{'is-inline':inline}" @pointerenter="enter" @pointerleave="leave" @focusin="show" @focusout="blur" @keydown.esc="dismiss">
    <button v-if="!inline" ref="trigger" type="button" class="roster-trigger" :class="{expanded:open}" aria-controls="roster-panel" :aria-expanded="open" aria-label="查看或选择交接人员" @click="toggle">
      <User class="roster-icon" aria-hidden="true" />
      <span class="roster-summary-person" :class="sides[0].person.kind"><small>交班</small><strong>{{ sides[0].person.name }}</strong></span>
      <Right class="roster-direction" aria-hidden="true" />
      <span class="roster-summary-person" :class="sides[1].person.kind"><small>接班</small><strong>{{ sides[1].person.name }}</strong></span>
      <ArrowDown class="roster-chevron" aria-hidden="true" />
    </button>
    <div v-show="open || inline" id="roster-panel" class="roster-popover" role="group" aria-label="本班交接人员">
      <header><strong>本班交接人员</strong><span>岗位与班次</span><button v-if="!inline" type="button" aria-label="收起交接人员" @click="close(true)"><Close aria-hidden="true" /></button></header>
      <div v-for="side in sides" :key="side.role" class="roster-person" :class="side.role">
        <label :for="side.canPick ? 'roster-'+side.role : undefined">{{ side.label }}<small v-if="side.person.picked">已改选</small></label>
        <div>
          <ElSelect v-if="side.canPick" :id="'roster-'+side.role" class="roster-select" :teleported="false"
            :model-value="side.person.key" :placeholder="side.person.name" popper-class="roster-options"
            @change="emit('pick',side.role,$event)">
            <ElOption v-for="option in side.options" :key="option.key" :value="option.key" :label="option.name">
              <span class="roster-option-name">{{ option.name }}</span><small class="roster-post">{{ option.post }}</small>
            </ElOption>
          </ElSelect>
          <strong v-else class="roster-name">{{ side.person.name }}</strong>
          <span class="roster-source">{{ side.person.source }}</span>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.roster-disclosure{position:relative;min-width:0;justify-self:start;z-index:12}
.roster-disclosure.is-inline{width:100%;z-index:auto}.is-inline .roster-popover{position:static;width:100%;padding:0;border:0;box-shadow:none;border-radius:0}.is-inline .roster-popover::before{display:none}
.roster-trigger{display:flex;align-items:center;gap:10px;max-width:100%;padding:9px 12px;border:1px solid #d4deed;border-radius:9px;background:#fff;color:#29476a;box-shadow:0 2px 4px #233c6405;transition:border-color .15s,background .15s,box-shadow .15s}
.roster-trigger:hover,.roster-trigger.expanded{border-color:#91aed6;background:#f0f6ff;box-shadow:0 3px 10px #305a9410}
.roster-summary-person{display:flex;align-items:baseline;gap:5px;min-width:0}.roster-summary-person small{font-size:11px;color:#71839b}.roster-summary-person strong{font-size:14px;overflow-wrap:anywhere}
.roster-summary-person.pending,.roster-summary-person.error{color:#a76322}.roster-icon{width:16px;height:16px;color:#6384b0;flex:none}.roster-direction{width:14px;height:14px;color:#91a2ba;flex:none}.roster-chevron{width:12px;height:12px;flex:none;transition:transform .15s}.expanded .roster-chevron{transform:rotate(180deg)}
.roster-popover{position:absolute;top:calc(100% + 8px);left:0;width:min(400px,calc(var(--app-viewport-width) - 32px));padding:14px 16px;background:#fff;border:1px solid #d5e1f1;border-radius:12px;box-shadow:0 12px 36px #193f6926}
.roster-popover::before{content:'';position:absolute;left:0;right:0;top:-9px;height:9px}
.roster-popover header{display:flex;align-items:center;gap:10px;padding-bottom:11px;border-bottom:1px solid #e8edf5;color:#314e75;font-size:13px}.roster-popover header>span{font-size:11px;color:#8a98ac}.roster-popover header button{margin-left:auto;display:flex;padding:3px;border:0;background:none;color:#74869f}.roster-popover header svg{width:16px;height:16px}
.roster-person{display:grid;grid-template-columns:60px minmax(0,1fr);align-items:start;gap:12px;padding:13px 0 2px}.roster-person.incoming{padding-top:14px;margin-top:10px;border-top:1px solid #edf1f6}.roster-person label{font-size:12px;color:#4e709b;padding-top:6px}.roster-person.incoming label{color:#347a6b}.roster-person label small{display:block;font-size:10px;color:#8d9aab}
.roster-select{width:100%;--el-select-input-focus-border-color:#4d7abb}.roster-select :deep(.el-input__wrapper){background:#f6f8fc;box-shadow:0 0 0 1px #e0e7f2 inset}.roster-select :deep(.el-input__inner){height:30px;font-size:14px;font-weight:600;color:#2c4667;border:0;padding:0;background:none}
.roster-name{display:block;color:#35485d;font-size:15px;padding-top:3px}.roster-source{display:block;margin-top:5px;color:#73849b;font-size:11px;overflow-wrap:anywhere}
.roster-option-name{white-space:normal;overflow-wrap:anywhere}.roster-post{flex:none;padding:1px 5px;color:#476481;background:#edf2f7;border-radius:4px;font-size:11px;font-weight:500}
:global(.roster-options .el-select-dropdown__item){display:flex;align-items:center;justify-content:space-between;gap:12px;height:auto;min-height:36px;max-width:min(350px,85vw);padding:6px 12px;line-height:1.4}
:global(.roster-options .el-select-dropdown__item.selected){background:#edf4fb;color:#264e7a}
@media(min-width:651px) and (max-width:1200px){.roster-popover{left:auto;right:0}}
@media(max-width:650px){.roster-disclosure{width:100%}.roster-trigger{width:100%;justify-content:center}.roster-popover{width:100%}}
@media(prefers-reduced-motion:reduce){.roster-trigger,.roster-chevron{transition:none}}
</style>
