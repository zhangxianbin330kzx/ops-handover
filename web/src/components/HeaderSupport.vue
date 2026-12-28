<script setup>
import {computed} from 'vue';
import {normalizeSupportUrl} from '../domain/support-links.js';

const props = defineProps({helpUrl:{type:String,default:''}, feedbackUrl:{type:String,default:''}, dutyCalendarUrl:{type:String,default:''}, dutySigninUrl:{type:String,default:''}});
const links = computed(() => [
  {key:'calendar',label:'值班日历',url:normalizeSupportUrl(props.dutyCalendarUrl)},
  {key:'signin',label:'值班签到',url:normalizeSupportUrl(props.dutySigninUrl)},
  {key:'help',label:'帮助指南',url:normalizeSupportUrl(props.helpUrl)},
  {key:'feedback',label:'问题反馈',url:normalizeSupportUrl(props.feedbackUrl)},
]);
</script>

<template>
  <div class="header-support">
    <slot />
    <div class="support-actions" role="group" aria-label="值班日历、签到、帮助与反馈">
      <component v-for="item in links" :key="item.key" :is="item.url?'a':'button'"
        class="support-entry" :class="['support-'+item.key,{'is-unavailable':!item.url}]"
        :href="item.url || undefined" :target="item.url?'_blank':undefined" :rel="item.url?'noopener noreferrer':undefined"
        :type="item.url?undefined:'button'" :aria-disabled="item.url?undefined:'true'"
        :aria-label="item.label+(item.url?'（在新标签页打开）':'（暂未开放）')">
        <span class="support-icon" aria-hidden="true">
          <svg v-if="item.key==='calendar'" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round">
            <rect x="3" y="5" width="18" height="16" rx="2" /><path d="M7 3v4M17 3v4M3 11h18M8 15h2M14 15h2M8 18h2" />
          </svg>
          <svg v-else-if="item.key==='signin'" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round">
            <rect x="4" y="4" width="16" height="17" rx="2" /><rect x="8" y="2" width="8" height="4" rx="1" /><path d="m8 13 3 3 5-6" />
          </svg>
          <svg v-else-if="item.key==='help'" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round">
            <path d="M5 4.5h10a3 3 0 0 1 3 3V20H7a3 3 0 0 1-3-3V5.5a1 1 0 0 1 1-1Z" />
            <path d="M4 17a3 3 0 0 1 3-3h11M10 8a2 2 0 1 1 3.2 1.6c-.8.5-1.2.8-1.2 1.4M12 12.6h.01" />
          </svg>
          <svg v-else viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round">
            <path d="M20 11.5V15a3 3 0 0 1-3 3H9l-5 3v-5a3 3 0 0 1-1-2V7a3 3 0 0 1 3-3h7M7 9h5M7 13h8M18 2l1.1 2.9L22 6l-2.9 1.1L18 10l-1.1-2.9L14 6l2.9-1.1L18 2Z" />
          </svg>
        </span>
        <span class="support-tooltip" aria-hidden="true">{{ item.label }}{{ item.url?'':' · 暂未开放' }}</span>
      </component>
    </div>
  </div>
</template>

<style scoped>
.header-support{display:flex;align-items:center;justify-content:flex-end;flex-wrap:wrap;gap:10px 14px;min-width:0;max-width:100%;margin-left:auto;padding:8px 0}
.header-support :slotted(.environment){margin:0}
.support-actions{display:flex;align-items:center;flex-wrap:wrap;gap:8px;min-width:0}
.support-entry{--support-accent:#b8d8ff;--support-tint:#74adf21a;position:relative;display:inline-flex;align-items:center;justify-content:center;flex:none;width:36px;height:36px;padding:0;border:1px solid #ffffff21;border-radius:11px;background:linear-gradient(135deg,#ffffff0c,#ffffff03);color:#e4edfb;font-size:12px;line-height:1.2;white-space:nowrap;text-decoration:none;transition:transform .16s ease,background .16s ease,border-color .16s ease,box-shadow .16s ease}
.support-entry.support-feedback{--support-accent:#eed0a0;--support-tint:#e6ba771a}
.support-entry.support-calendar{--support-accent:#a6ddcc;--support-tint:#83cbb51a}
.support-icon{display:grid;place-items:center;flex:none;width:23px;height:23px;border-radius:7px;background:var(--support-tint);color:var(--support-accent)}
.support-icon svg{width:17px;height:17px}
.support-entry:not(.is-unavailable):hover{transform:translateY(-1px);background:#ffffff0e;border-color:#ffffff47;box-shadow:0 4px 12px #0b15252b}
.support-entry:focus-visible{outline:2px solid var(--support-accent);outline-offset:3px}
.support-entry.is-unavailable{cursor:default;color:#c5d0e3}
.support-tooltip{position:absolute;z-index:10;top:calc(100% + 9px);left:50%;padding:7px 10px;border:1px solid #dbe3ef;border-radius:7px;background:#fff;color:#344e71;font-size:12px;box-shadow:0 5px 16px #172b4d1a;pointer-events:none;opacity:0;visibility:hidden;transform:translate(-50%,-3px);transition:opacity .16s ease,transform .16s ease,visibility .16s}
.support-tooltip::before{content:'';position:absolute;top:-5px;left:calc(50% - 4px);width:8px;height:8px;background:#fff;border-top:1px solid #dbe3ef;border-left:1px solid #dbe3ef;transform:rotate(45deg)}
.support-feedback .support-tooltip::before{left:auto;right:14px}
.support-entry:hover .support-tooltip,.support-entry:focus-visible .support-tooltip{opacity:1;visibility:visible;transform:translate(-50%,0)}
@media(max-width:650px){.header-support{width:100%;justify-content:center;margin-left:0;padding:0}.header-support :slotted(.environment){flex-basis:100%;width:auto;text-align:center}.support-actions{justify-content:center}}
@media(prefers-reduced-motion:reduce){.support-entry,.support-tooltip{transition:none}.support-entry:not(.is-unavailable):hover{transform:none}}
</style>
