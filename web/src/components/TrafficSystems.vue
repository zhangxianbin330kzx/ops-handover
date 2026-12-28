<script setup>
import {computed} from 'vue';
import RoomFlowList from './RoomFlowList.vue';
import AutoSwitchState from './AutoSwitchState.vue';
import {trafficCardSpans} from '../domain/traffic-layout.js';

const props = defineProps({rows:{type:Array,required:true}});
const mediumSpans = computed(() => trafficCardSpans(props.rows.length, 2));
const wideSpans = computed(() => trafficCardSpans(props.rows.length, 4));
</script>

<template>
  <div class="online-grid traffic-systems" aria-label="各系统流量与自动切换">
    <article v-for="(row,index) in rows" :key="row.code" class="online-detail traffic-system"
      :style="{'--medium-span':mediumSpans[index],'--wide-span':wideSpans[index]}"
      :class="{attention:row.autoSwitch===false}" :aria-label="row.code+' · '+row.name">
      <header class="traffic-system-header">
        <h3><strong>{{ row.code }}</strong><span>{{ row.name }}</span></h3>
        <div class="traffic-switch"><span class="switch-caption">自动切换</span><AutoSwitchState :value="row.autoSwitch" /></div>
      </header>
      <RoomFlowList :flows="row.flows" />
    </article>
  </div>
</template>

<style scoped>
.traffic-systems{grid-template-columns:repeat(12,minmax(0,1fr));gap:12px;margin:0}
.traffic-system{grid-column:span 12;padding:14px 16px;background:#f8fafd;border-color:#e3e9f1}
.traffic-system.attention{background:#fffcf6;border-color:#e9d7b6}
.traffic-system .traffic-system-header{display:flex;align-items:flex-start;justify-content:space-between;gap:12px;margin:0 0 14px}
.traffic-system h3{display:block;min-width:0;margin:0;line-height:1.5;overflow-wrap:anywhere}
.traffic-system h3 strong{display:block;font-size:14px;font-weight:650;color:#294b77}
.traffic-system h3>span{display:block;margin-top:3px;color:#728199;font-size:12px;font-weight:400}
.traffic-switch{display:flex;flex-direction:column;align-items:flex-end;gap:4px;flex:none}
.switch-caption{font-size:10px;line-height:1.5;color:#7c8ba0}
@media(min-width:720px){.traffic-system{grid-column:span var(--medium-span)}}
@media(min-width:1200px){.traffic-system{grid-column:span var(--wide-span)}}
</style>
