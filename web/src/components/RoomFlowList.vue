<script setup>
import {computed} from 'vue';
import {flowAvailable, formatPercent} from '../domain/sources.js';
import {isThreeRoomActive, trafficRoomColor, trafficRoomLabels} from '../domain/traffic-layout.js';

const props = defineProps({flows:{type:Array,required:true}, compact:Boolean});
const visible = computed(() => props.compact ? props.flows.slice(0,3) : props.flows);
const labels = computed(() => trafficRoomLabels(props.flows));
const threeActive = computed(() => isThreeRoomActive(props.flows));
const complete = computed(() => flowAvailable({flows: props.flows}));
</script>

<template>
  <div class="room-flow-list" :class="{compact, 'three-active':threeActive}">
    <template v-if="flows.length">
      <div v-if="threeActive && complete && !compact" class="tri-combined">
        <span class="tri-caption">三机房均有流量 · 自动三色分流</span>
        <div class="tri-bar" aria-hidden="true">
          <span v-for="(flow,index) in flows" :key="flow.room" class="tri-seg" :style="{width:flow.percent+'%',background:trafficRoomColor(index,flows)}" />
        </div>
      </div>
      <ul :class="{tripled: (threeActive || visible.length===3) && !compact}" aria-label="机房流量占比">
        <li v-for="(flow,index) in visible" :key="flow.room" :style="threeActive && !compact ? {'--room-color':trafficRoomColor(index,flows)} : undefined">
          <span class="room-name"><i class="room-dot" :style="{background:trafficRoomColor(index,flows)}" aria-hidden="true" />{{ labels[index] || flow.room }}</span>
          <span class="room-percent">{{ formatPercent(flow.percent) }}</span>
          <span v-if="flow.percent !== null" class="room-meter" aria-hidden="true"><span :style="{width:flow.percent+'%',background:trafficRoomColor(index,flows)}"></span></span>
        </li>
      </ul>
    </template>
    <p v-else class="room-flow-note">未返回机房流量</p>
    <p v-if="visible.length < flows.length" class="room-flow-note">另有 {{ flows.length-visible.length }} 个机房，见详情</p>
  </div>
</template>

<style scoped>
.room-flow-list { min-width: 0; }
.tri-combined { margin-bottom: 10px; display: grid; gap: 5px; }
.tri-caption { font-size: 11px; font-weight: 600; color: #1b7a5e; }
.tri-bar { display: flex; gap: 2px; height: 9px; border-radius: 5px; overflow: hidden; background: #e8eff7; }
.tri-seg { height: 100%; flex: none; border-radius: 2px; }
.room-flow-list ul { display: grid; gap: 10px; margin: 0; padding: 0; list-style: none; }
.room-flow-list li {
  display: grid; grid-template-columns: minmax(0, 1fr) minmax(30px, 1.4fr) minmax(4ch, max-content);
  align-items: center; gap: 4px 9px; font-size: 12px; line-height: 1.4;
}
.room-flow-list ul.tripled { grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 8px; }
.room-flow-list ul.tripled li {
  display: flex; flex-direction: column; align-items: stretch; gap: 4px;
  padding: 7px 8px; border: 1px solid #dce6f2; border-top: 3px solid var(--room-color, #4274ca);
  border-radius: 6px; background: #fff;
}
.room-flow-list ul.tripled .room-percent { text-align: left; font-size: 14px; }
.room-flow-list ul.tripled .room-meter { width: 100%; height: 5px; }
.room-name,.room-percent { min-width: 0; overflow-wrap: anywhere; white-space: normal; }
.room-name { color: #415c7c; display: inline-flex; align-items: center; gap: 5px; }
.room-dot { width: 7px; height: 7px; border-radius: 50%; flex: none; }
.room-percent { grid-column: 3; grid-row: 1; font-weight: 600; max-width: 12ch; color: #274d76; text-align: right; font-variant-numeric: tabular-nums; }
.room-meter { grid-column: 2; grid-row: 1; height: 5px; overflow: hidden; border-radius: 3px; background: #e1e8f1; }
.room-meter > span { display: block; height: 100%; background: #4274ca; }
.room-flow-note { color: #6b7c95; font-size: 12px; overflow-wrap: anywhere; }
ul + .room-flow-note { margin-top: 6px; }
.compact ul { gap: 6px; }
.compact li { grid-template-columns:minmax(3em,.6fr) minmax(16px,2fr) 5.5ch; gap:3px 6px; }
.compact li,.compact .room-flow-note { font-size:11px; }
.compact .room-name { justify-content: flex-end; text-align: right; }
.compact .room-meter { height: 3px; }
</style>
