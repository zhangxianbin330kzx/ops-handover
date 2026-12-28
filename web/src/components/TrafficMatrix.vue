<script setup>
import {computed, nextTick, onBeforeUnmount, onMounted, ref, watch} from 'vue';
import {formatPercent, flowAvailable} from '../domain/sources.js';
import {isLoneSecondaryRoom, isThreeRoomActive, trafficRoomColor as roomColor, trafficRoomLabels} from '../domain/traffic-layout.js';
import {CircleCheck, Warning, QuestionFilled} from '@element-plus/icons-vue';
const props=defineProps({rows:{type:Array,required:true},visibleRows:{type:Number,default:4}});
const roomLabels=computed(()=>props.rows.map(row=>trafficRoomLabels(row.flows)));
const threeRoomCount=computed(()=>props.rows.filter(row=>isThreeRoomActive(row.flows)).length);
const expanded=ref(false), scroller=ref(null), table=ref(null), collapsedHeight=ref(245);
let observer, rafId;
function measureRows() {
  const last=table.value?.tBodies[0]?.rows[props.visibleRows-1];
  // Layout offsets exclude CSS zoom, matching the max-height assigned below.
  if (last) collapsedHeight.value=last.offsetTop+last.offsetHeight;
}
function scheduleMeasure() {
  if (typeof cancelAnimationFrame === 'function') cancelAnimationFrame(rafId);
  if (typeof requestAnimationFrame === 'function') rafId = requestAnimationFrame(measureRows);
  else measureRows();
}
function toggleRows() {
  expanded.value=!expanded.value;
  if (!expanded.value && scroller.value) scroller.value.scrollTop=0;
}
watch(() => props.rows, async () => {
  expanded.value=false;
  await nextTick();
  if (scroller.value) scroller.value.scrollTop=0;
  measureRows();
});
onMounted(() => {
  measureRows();
  observer=new ResizeObserver(scheduleMeasure);
  observer.observe(table.value);
});
onBeforeUnmount(() => { if (typeof cancelAnimationFrame === 'function') cancelAnimationFrame(rafId); observer?.disconnect(); });
</script>

<template>
  <div ref="scroller" class="traffic-scroll" :class="{limited:rows.length>visibleRows && !expanded}" :style="{'--traffic-height':collapsedHeight+'px'}" :tabindex="rows.length>visibleRows && !expanded ? 0 : undefined" role="region" aria-label="交易流量列表，可滚动查看其他系统">
  <table ref="table" class="traffic-matrix" aria-label="各系统流量与自动切换">
    <thead><tr><th scope="col">系统</th><th scope="col">机房流量分配</th><th scope="col">自动切换</th></tr></thead>
    <tbody>
      <tr v-for="(row,rowIndex) in rows" :key="row.code" :class="{attention:row.autoSwitch===false,unknown:row.autoSwitch===null,'three-room-active':isThreeRoomActive(row.flows)}">
        <th scope="row">
          <strong>{{ row.code }}</strong>
          <small>{{ row.name }}</small>
          <span v-if="isThreeRoomActive(row.flows)" class="tri-room-badge" title="检测到三个机房均有流量，已自动按三色三等分展示">三机房分流</span>
        </th>
        <td>
          <div v-if="row.flows.length" class="flow-distribution" :class="{'secondary-only':isLoneSecondaryRoom(row.flows),'three-room':isThreeRoomActive(row.flows)}">
            <div v-if="flowAvailable(row)" class="flow-track" :class="{tri:isThreeRoomActive(row.flows)}" aria-hidden="true">
              <span v-for="(flow,index) in row.flows" :key="flow.room" class="flow-segment" :style="{width:flow.percent+'%',background:roomColor(index,row.flows)}" />
            </div>
            <span v-else class="flow-unverified">占比待核实</span>
            <ul class="flow-labels" :class="{paired:row.flows.length===2,tripled:row.flows.length===3 || isThreeRoomActive(row.flows)}" aria-label="机房流量占比">
              <li v-for="(flow,index) in row.flows" :key="flow.room" :style="isThreeRoomActive(row.flows)?{'--tri-color':roomColor(index,row.flows)}:undefined">
                <i :style="{background:roomColor(index,row.flows)}" aria-hidden="true" />
                <span class="flow-room" :title="flow.room">{{ roomLabels[rowIndex][index] }}</span>
                <strong>{{ formatPercent(flow.percent) }}</strong>
              </li>
            </ul>
          </div>
          <span v-else class="flow-unavailable">未返回机房流量</span>
        </td>
        <td><span class="switch-status" :class="row.autoSwitch===null?'unknown':row.autoSwitch?'enabled':'disabled'" title="自动切换状态（只读）"><component :is="row.autoSwitch===null?QuestionFilled:row.autoSwitch?CircleCheck:Warning" aria-hidden="true" />{{ row.autoSwitch===null?'未提供':row.autoSwitch?'开启':'关闭' }}</span></td>
      </tr>
    </tbody>
  </table>
  </div>
  <div v-if="rows.length>visibleRows" class="traffic-list-controls"><span>{{ expanded ? '已展开全部 '+rows.length+' 个系统' : '共 '+rows.length+' 个系统 · 滚动查看更多' }}<template v-if="threeRoomCount"> · 含 {{ threeRoomCount }} 套三机房分流</template></span><button type="button" :aria-expanded="expanded" @click="toggleRows">{{ expanded ? '收起为 '+visibleRows+' 条' : '展开全部' }}</button></div>
</template>

<style scoped>
.traffic-scroll{min-width:0;overflow:auto;scrollbar-gutter:stable;scrollbar-width:thin;scrollbar-color:#a7bad3 #f2f5fa}
.traffic-scroll.limited{max-height:var(--traffic-height)}
.traffic-scroll:focus-visible{outline:2px solid #6392dd;outline-offset:-2px}
.traffic-scroll::-webkit-scrollbar{width:7px;height:7px}.traffic-scroll::-webkit-scrollbar-thumb{background:#a7bad3;border-radius:5px}.traffic-scroll::-webkit-scrollbar-track{background:#f2f5fa}
.traffic-scroll.limited thead th{position:sticky;top:0;z-index:1;box-shadow:0 1px #dce5f0}
.traffic-list-controls{display:flex;align-items:center;justify-content:space-between;gap:10px;padding:5px 14px;border-top:1px solid #e7edf5;background:#f8fafc;color:#718198;font-size:11px}
.traffic-list-controls button{border:0;background:none;color:#35659f;font:inherit;padding:2px 0;cursor:pointer}
.traffic-list-controls button:hover{text-decoration:underline}
.traffic-matrix{table-layout:fixed;margin:0;font-size:13px;line-height:1.45}
.traffic-matrix th,.traffic-matrix td{padding:7px 14px;white-space:normal;border-bottom:1px solid #e7edf5;vertical-align:middle}
.traffic-matrix thead th{background:#f1f5fa;color:#52637b;font-size:12px;font-weight:600}
.traffic-matrix th:first-child{width:31%}.traffic-matrix th:last-child{width:92px}
.traffic-matrix tbody th{background:transparent;text-align:left;font-weight:400}
.traffic-matrix tbody th strong{display:inline-block;padding:1px 6px;border-radius:5px;color:#2b5797;background:#eaf1fb;font-size:12.5px;white-space:nowrap}
.traffic-matrix small{display:inline-block;margin-left:6px;color:#66758a;font-size:12px;white-space:nowrap}
.tri-room-badge{display:inline-block;margin-left:5px;padding:0 5px;border-radius:4px;background:#e8f6f1;color:#1b7a5e;border:1px solid #b8e2d4;font-size:10px;font-weight:600;vertical-align:middle;white-space:nowrap}
.traffic-matrix tbody tr{transition:background .15s}.traffic-matrix tbody tr:nth-child(even){background:#fafbfd}
.traffic-matrix tbody tr.attention{background:#fffbef}.traffic-matrix tbody tr.unknown{background:#f7f8fa}
.traffic-matrix tbody tr:hover{background:#eef5ff}.traffic-matrix tbody tr.attention:hover{background:#fff4db}
.flow-distribution{width:100%;max-width:320px}
.flow-distribution.three-room{max-width:100%}
.flow-track{display:flex;height:7px;overflow:hidden;background:#e6edf6;border-radius:4px}
.flow-track.tri{height:9px;gap:2px;background:#eef3f9;border-radius:5px}
.flow-segment{height:100%;flex:none;border-radius:2px}
.flow-labels{display:flex;flex-wrap:wrap;justify-content:space-between;gap:3px 12px;list-style:none;padding:0;margin:5px 0 0}
.flow-labels li{display:flex;align-items:center;gap:5px;min-width:0;font-size:12px;color:#52637b;line-height:1.4}
.flow-labels.paired{display:grid;grid-template-columns:repeat(2,minmax(0,1fr))}
.flow-labels.paired li{flex-wrap:wrap}.flow-labels.paired li:last-child{justify-self:end}
.flow-labels.tripled{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:6px;margin-top:6px}
.flow-labels.tripled li{flex-wrap:nowrap;justify-content:center;padding:2px 5px;border-radius:4px;background:#f7faff;border:1px solid #e2eaf4;border-left:3px solid var(--tri-color,#3474c8);font-size:11.5px;gap:4px}
.secondary-only .flow-labels{justify-content:flex-end;align-items:flex-end}
.flow-labels i{width:6px;height:6px;border-radius:50%;flex:none}.flow-room{overflow-wrap:anywhere}.flow-labels strong{font-size:12px;font-weight:600;font-variant-numeric:tabular-nums;color:#344d6d;white-space:nowrap}
.flow-unavailable,.flow-unverified{color:#7d6a46;font-size:12px}.flow-unverified{display:block;border-bottom:1px dashed #a9b4c3;padding-bottom:2px}
.switch-status{display:inline-flex;align-items:center;gap:4px;font-size:12px;font-weight:600;white-space:nowrap}.switch-status svg{width:14px;height:14px;flex:none}
.enabled{color:#267653}.disabled{color:#996213;background:#fff2ce;border:1px solid #eed59c;border-radius:5px;padding:2px 5px}.switch-status.unknown{color:#647085;border-bottom:1px dashed #9da8b8}
@media(max-width:560px){.traffic-matrix th,.traffic-matrix td{padding:8px}.traffic-matrix th:first-child{width:25%}.traffic-matrix th:last-child{width:76px}.traffic-matrix small{display:block;margin:4px 0 0;font-size:11px}.traffic-matrix tbody th strong{font-size:12px}.switch-status{font-size:11px}.flow-labels{gap:4px;flex-direction:column}.flow-labels.tripled{grid-template-columns:repeat(3,minmax(0,1fr))}.flow-labels li{font-size:11px}.flow-labels strong{font-size:11px}}
@media(prefers-reduced-motion:reduce){.traffic-matrix tbody tr{transition:none}}
</style>

