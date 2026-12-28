<script setup>
import {computed, ref, watch} from 'vue';
import {useBulkSelection} from '../composables/useBulkSelection.js';

const props = defineProps({module:{type:Object,required:true}, checks:Object, editable:Boolean, busy:Boolean, reviewActions:Object});
const emit = defineEmits(['check','bulk']);
const orders = computed(() => props.module.data?.orders ?? []);
const systems = computed(() => Object.entries(props.module.data?.systems ?? {}).sort((a,b) => b[1]-a[1]));
const expanded = ref(false);
const shownSystems = computed(() => expanded.value ? systems.value : systems.value.slice(0,4));
const checkedCount = computed(() => orders.value.reduce((n,row) => n + Number(props.checks?.[row.id] === true),0));
const status = ref(props.editable && checkedCount.value < orders.value.length ? 'pending' : 'all');
const query = ref(''), page = ref(1), size = ref(10);
const options = computed(() => [
  {key:'pending',label:'待核对',count:orders.value.length-checkedCount.value},
  {key:'all',label:'全部',count:orders.value.length},
  {key:'checked',label:'已核对',count:checkedCount.value},
]);
const matches = computed(() => {
  const keyword = query.value.trim().toLowerCase();
  return orders.value.filter(row => row.number.toLowerCase().includes(keyword) &&
    (!props.checks || status.value === 'all' || (status.value === 'checked') === !!props.checks[row.id]));
});
const pages = computed(() => Math.max(1,Math.ceil(matches.value.length/size.value)));
const offset = computed(() => (page.value-1)*size.value);
const rows = computed(() => matches.value.slice(offset.value,offset.value+size.value)
  .map(row => ({...row,checked:!!props.checks?.[row.id]})));
const scope = computed(() => JSON.stringify([query.value,status.value,page.value,size.value]));
const {selectedIds,uncheckedIds,checkedIds,allSelected,partlySelected,selectRow,selectPage} = useBulkSelection(rows,scope);
const viewport = ref(null);
watch([query,status,size], () => {page.value=1;});
watch(pages, last => {page.value=Math.min(page.value,last);});
watch(scope, () => {if(viewport.value) viewport.value.scrollTop=0;});
function batch(checked) {
  const ids = checked ? (selectedIds.value.length ? uncheckedIds.value : rows.value.filter(row => !row.checked).map(row => row.id)) : checkedIds.value;
  if (!props.editable || props.busy || !ids.length) return;
  emit('bulk',[...ids],checked);
}
function jump(event) {
  const n = Number(event.target.value);
  if (Number.isInteger(n) && n > 0) page.value=Math.min(n,pages.value);
  event.target.value=page.value;
}
</script>

<template>
  <section aria-label="高权工单明细" class="rights-details">
    <Teleport v-if="checks && editable && !orders.length" :to="reviewActions" :disabled="!reviewActions">
      <button type="button" class="button small" :class="checks['rights-review']?'review-undo':'review-confirm'" :disabled="busy"
        @click="emit('check','rights-review',!checks['rights-review'])">
        {{ checks['rights-review']?'取消本项核对':module.status==='ok'?'已查看系统统计，确认高权工单清单为空':'已知悉接口状态，权限申请情况待核实' }}
      </button>
    </Teleport>
    <div v-if="checks && !editable && !orders.length" class="rights-ack">
      <span class="status-chip" :class="module.status==='ok' && checks['rights-review']?'success':'warning'">
        {{ checks['rights-review']?(module.status==='ok'?'已核对':'已知悉 · 待核实'):(module.status==='ok'?'待核对':'待核实') }}
      </span>
    </div>
    <template v-if="module.status==='ok'">
      <div class="rights-layout">
        <section class="rights-list">
          <header class="rights-head">
            <h4>工单清单 <span class="rights-total">{{ orders.length }}</span></h4>
            <label v-if="orders.length" class="rights-search">
              <svg aria-hidden="true" viewBox="0 0 20 20"><circle cx="8" cy="8" r="5.5"/><path d="m12 12 4.5 4.5"/></svg>
              <input v-model="query" aria-label="搜索工单号" type="search" placeholder="搜索工单号">
            </label>
          </header>
          <template v-if="orders.length">
            <div v-if="checks" class="rights-tools">
              <div role="group" aria-label="按核对状态筛选" class="rights-tabs">
                <button v-for="option in options" :key="option.key" type="button" :aria-pressed="status===option.key"
                  @click="status=option.key">{{ option.label }} <b>{{ option.count }}</b></button>
              </div>
              <span v-if="editable && selectedIds.length" class="rights-selection-count">已选 {{ selectedIds.length }} 个</span>
              <Teleport v-if="editable" :to="reviewActions" :disabled="!reviewActions">
                <button v-if="checkedIds.length" type="button" class="button small review-undo" :disabled="busy" @click="batch(false)">取消所选核对</button>
                <button type="button" class="button small review-confirm" :disabled="busy || (selectedIds.length ? !uncheckedIds.length : !rows.some(row=>!row.checked))"
                  @click="batch(true)">{{ selectedIds.length?'核对所选':'核对本页' }}</button>
              </Teleport>
            </div>
            <div ref="viewport" class="rights-table-wrap" :class="{scrollable:size>10}">
              <table aria-label="高权工单清单" class="rights-table">
                <thead><tr>
                  <th v-if="editable" class="select-cell"><input type="checkbox" aria-label="选择本页工单"
                    :checked="allSelected" :indeterminate="partlySelected" :disabled="busy || !rows.length"
                    @change="selectPage($event.target.checked)"></th>
                  <th class="ordinal" scope="col">序号</th><th scope="col">工单号</th>
                  <th v-if="checks" class="state-cell" scope="col">核对状态</th>
                  <th v-if="editable" class="action-cell" scope="col">操作</th>
                </tr></thead>
                <tbody>
                  <tr v-for="(row,index) in rows" :key="row.id" :class="{chosen:selectedIds.includes(row.id)}">
                    <td v-if="editable" class="select-cell"><input type="checkbox" :aria-label="'选择 '+row.number" :checked="selectedIds.includes(row.id)"
                      :disabled="busy" @change="selectRow(row.id,$event.target.checked)"></td>
                    <td class="ordinal">{{ offset+index+1 }}</td><td class="order-number">{{ row.number }}</td>
                    <td v-if="checks" class="state-cell"><span class="status-chip" :class="row.checked?'success':'warning'">{{ row.checked?'已核对':'待核对' }}</span></td>
                    <td v-if="editable" class="action-cell"><button type="button" class="text-button review-row-action" :aria-label="(row.checked?'撤销核对 ':'核对 ')+row.number"
                      :disabled="busy" @click="emit('check',row.id,!row.checked)">{{ row.checked?'撤销':'核对' }}</button></td>
                  </tr>
                </tbody>
              </table>
              <p v-if="!rows.length" class="rights-empty">{{ query.trim()?'没有匹配的工单号':status==='pending'?'没有待核对工单':'没有已核对工单' }}
                <button v-if="query.trim()" class="text-button" @click="query=''">清除搜索</button></p>
            </div>
            <nav class="rights-pages" aria-label="工单分页">
              <span>{{ matches.length ? offset+1 : 0 }}–{{ offset+rows.length }} / {{ matches.length }} 个</span>
              <label>每页 <select v-model.number="size" aria-label="每页工单数"><option v-for="n in [10,20,50]" :key="n" :value="n">{{ n }}</option></select></label>
              <div class="rights-page-buttons">
                <button class="button ghost small" :disabled="page<=1" @click="page--" aria-label="上一页工单">‹</button>
                <label><input type="number" min="1" :max="pages" :value="page" aria-label="工单页码" @change="jump" @keydown.enter="jump"> / {{ pages }}</label>
                <button class="button ghost small" :disabled="page>=pages" @click="page++" aria-label="下一页工单">›</button>
              </div>
            </nav>
          </template>
          <p v-else class="rights-empty">本次无高权工单</p>
        </section>
        <aside class="rights-systems">
          <header><h4>各系统权限申请工单数</h4><span>{{ systems.filter(([,n])=>n>0).length }} 个系统</span></header>
          <ol v-if="systems.length" :key="expanded" class="rights-bars" :class="{expanded}" :tabindex="expanded ? 0 : undefined" aria-label="各系统权限申请工单数">
            <li v-for="[name,count] in shownSystems" :key="name"><div><strong>{{ name }}</strong><span>{{ count }}</span></div>
              <div class="bar-track" aria-hidden="true"><i :style="{width:(systems[0][1] ? count/systems[0][1]*100 : 0)+'%'}"></i></div></li>
          </ol>
          <p v-else class="muted">本次无分系统统计记录</p>
          <button v-if="systems.length>4" class="text-button" :aria-expanded="expanded" @click="expanded=!expanded">{{ expanded?'收起系统':'查看全部 '+systems.length+' 个系统' }}</button>
        </aside>
      </div>
    </template>
    <p v-else class="module-state unknown">{{ module.message }}{{ module.message.includes('待核实')?'':'，待核实' }}</p>
  </section>
</template>

<style scoped>
:global(.app-modal.rights-detail-modal){width:min(940px,calc(var(--app-viewport-width) - 28px))}
.rights-details{container-type:inline-size;color:#233956;min-width:0}
.rights-layout{display:grid;grid-template-columns:minmax(0,1fr) minmax(226px,23%);gap:18px;align-items:start}
.rights-list,.rights-systems{min-width:0}
.rights-head,.rights-tools,.rights-pages,.rights-page-buttons,.rights-tabs,.rights-systems header,.rights-bars li>div:first-child{display:flex;align-items:center;gap:8px}
.rights-head,.rights-tools,.rights-systems header,.rights-bars li>div:first-child{justify-content:space-between}
.rights-head,.rights-tools{flex-wrap:wrap;margin:0 0 12px}
.rights-details h4{margin:0;font-size:15px;color:#243b55}
.rights-total{display:inline-block;border-radius:5px;background:#eaf0f9;color:#405f8a;padding:2px 7px;margin-left:4px;font:600 12px/1.4 system-ui;font-variant-numeric:tabular-nums}
.rights-search{display:flex;align-items:center;gap:7px;border:1px solid #cbd6e5;border-radius:6px;background:white;padding:0 9px;width:min(190px,100%)}
.rights-search:focus-within{outline:2px solid #4b76ac;outline-offset:1px}
.rights-search svg{width:15px;fill:none;stroke:#5c708a;stroke-width:1.6;flex:none}
.rights-search input{width:100%;min-width:0;height:31px;padding:0;border:0;background:transparent;font-size:12px;outline:none}
.rights-tabs{border-bottom:1px solid #d9e1eb;gap:12px}
.rights-tabs button{border:none;border-bottom:2px solid transparent;background:transparent;padding:7px 0;color:#536781;font-size:12px}
.rights-tabs button[aria-pressed=true]{color:#264e83;border-bottom-color:#4675ab;font-weight:650}
.rights-tabs b{font-weight:500;font-variant-numeric:tabular-nums}
.rights-selection-count{font-size:12px;color:#536781}
.rights-table-wrap{overflow:auto;border:1px solid #dce4ee;border-radius:7px;background:white}
.rights-table-wrap.scrollable{max-height:400px}
.rights-table{border-collapse:separate;border-spacing:0;table-layout:fixed;width:100%;margin:0;font-size:13px}
.rights-table th,.rights-table td{text-align:left;padding:8px 10px;border:0;border-bottom:1px solid #edf1f6}
.rights-table th{position:sticky;top:0;z-index:1;background:#f3f6fa;color:#526982;font-size:12px;font-weight:600}
.rights-table tr:last-child td{border-bottom:0}
.rights-table tbody tr:hover,.rights-table tr.chosen{background:#f1f6fd}
.rights-table .ordinal{width:48px;color:#657991;font-variant-numeric:tabular-nums;text-align:center}
.rights-table .select-cell{width:34px;text-align:center;padding:6px}
.rights-details input[type=checkbox]{accent-color:#3c68a1;width:15px;height:15px;vertical-align:middle;cursor:pointer}
.order-number{font:500 13px/1.4 ui-monospace,SFMono-Regular,Consolas,monospace;overflow-wrap:anywhere}
.rights-table .state-cell{width:80px}.rights-table .action-cell{width:52px;text-align:center;padding:6px}
.rights-pages{margin-top:10px;flex-wrap:wrap;justify-content:space-between;font-size:12px;color:#526982;font-variant-numeric:tabular-nums}
.rights-pages input,.rights-pages select{background:white;color:#334d6e;border:1px solid #ccd7e4;border-radius:5px;text-align:center;padding:3px 4px}
.rights-page-buttons input{width:3.4em;appearance:textfield}.rights-page-buttons input::-webkit-inner-spin-button{appearance:none}
.rights-page-buttons button{line-height:1;font-size:18px;padding:3px 9px}
.rights-systems{background:#f6f8fb;border:1px solid #dde5ef;border-radius:8px;padding:14px}
.rights-systems header{flex-wrap:wrap;gap:4px;margin-bottom:8px}.rights-systems h4{font-size:13px}.rights-systems header span{font-size:12px;color:#526982}
.rights-bars{list-style:none;margin:0;padding:0}.rights-bars li{margin:10px 0;font-size:12px}.rights-bars strong{overflow-wrap:anywhere}
.rights-bars.expanded{max-height:min(224px,32vh);overflow-y:auto;overscroll-behavior-y:contain;scrollbar-gutter:stable}
.rights-bars.expanded:focus-visible{outline:2px solid #4b76ac;outline-offset:2px}
.rights-bars span{white-space:nowrap;font-variant-numeric:tabular-nums}
.bar-track{height:4px;background:#e0e7f0;border-radius:4px;margin-top:5px}.bar-track i{display:block;height:100%;border-radius:inherit;background:#6586b0}
.rights-empty{padding:18px;text-align:center;font-size:13px;color:#526982}
.rights-ack{display:flex;align-items:center;gap:8px;margin-bottom:14px}
@container(max-width:640px){
  .rights-layout{grid-template-columns:1fr;gap:14px}
  .rights-systems{grid-row:1;padding:10px 12px}
  .rights-bars{display:grid;grid-template-columns:repeat(auto-fit,minmax(90px,1fr));gap:12px}
  .rights-bars.expanded{max-height:min(128px,24vh)}
  .rights-bars li{margin:0}
  .rights-head{gap:6px}.rights-table .ordinal{width:36px}.rights-table .state-cell{width:65px}
  .rights-table td,.rights-table th{padding:7px 5px}.rights-search{max-width:54%}
}
</style>
