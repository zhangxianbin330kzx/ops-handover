<script setup>
import {summaryTone} from '../domain/overview.js';
import {computed, ref, watch} from 'vue';
import {timeText} from '../domain/handover.js';
import D from '../domain/ops-data.js';
import AppModal from './AppModal.vue';
const props = defineProps({records:Array,busy:Boolean,trash:Boolean,stale:Boolean,review:Object});
const emit = defineEmits(['open','refresh','view','prepare','cancel','confirm']);
const managing = ref(false), selected = ref([]);
const eligible = computed(() => props.records.filter(row => props.trash ? !!row.deleted_at : row.can_delete === true));
const selectedIds = computed(() => selected.value.filter(id => eligible.value.some(row => row.id === id)));
const allSelected = computed(() => eligible.value.length > 0 && selectedIds.value.length === eligible.value.length);
const direction = row => row.handover === 'morning' ? '早上 · 晚班交白班' : '晚上 · 白班交晚班';
watch(() => props.records, () => { selected.value = []; });
watch(() => props.trash, () => { selected.value = []; managing.value = false; });
function toggleManagement() { if (!props.busy) { managing.value = !managing.value; selected.value = []; } }
function selectRow(id, checked) {
  if (props.busy || props.stale) return;
  selected.value = checked ? [...new Set([...selected.value,id])] : selected.value.filter(value => value !== id);
}
function selectPage(checked) { if (!props.busy && !props.stale) selected.value = checked ? eligible.value.map(row => row.id) : []; }
function prepare() { if (managing.value && !props.busy && !props.stale && selectedIds.value.length) emit('prepare',[...selectedIds.value]); }
</script>

<template>
  <section class="panel history-panel">
    <header class="section-heading"><h2>{{ trash?'回收站':'已保存的交接记录' }}</h2><div class="history-actions"><button class="button ghost small" :disabled="busy" @click="emit('refresh')">刷新记录</button><button class="button small" :class="managing?'selected':'ghost'" :disabled="busy || stale" @click="toggleManagement">{{ managing?'完成管理':'管理' }}</button></div></header>
    <nav class="history-tabs" aria-label="历史记录范围"><button class="button small" :class="trash?'ghost':'selected'" :disabled="busy" :aria-pressed="!trash" @click="!trash || emit('view',false)">历史记录</button><button class="button small" :class="trash?'selected':'ghost'" :disabled="busy" :aria-pressed="trash" @click="trash || emit('view',true)">回收站</button></nav>
    <p class="muted">最近 100 条 · {{ trash?'恢复后重新进入历史列表，提醒不会自动恢复。':'记录内容只读。进入管理后，请手动选择需要清理的记录。' }}</p>
    <p v-if="stale" class="hint">当前列表尚未刷新成功。请刷新后重新选择记录，避免操作过期内容。</p>
    <div v-if="managing" class="history-manage-bar">
      <label><input type="checkbox" :checked="allSelected" :disabled="busy || stale || !eligible.length" @change="selectPage($event.target.checked)">选择本页可{{ trash?'恢复':'清理' }}记录</label>
      <span>已选择 {{ selectedIds.length }} 条</span>
      <button class="button small" :class="trash?'primary':'history-trash-button'" :disabled="busy || stale || !selectedIds.length" @click="prepare">{{ trash?'恢复所选记录':'移入回收站' }}</button>
    </div>
    <div class="table-wrap" tabindex="0" role="region" aria-label="历史交接记录表格，可左右滚动"><table><thead><tr><th v-if="managing">选择</th><th>交接日期</th><th>交接方向</th><th>记录类型</th><th>当前状态</th><th>版本 / 轮次</th><th>核对进度</th><th>批注</th><th>{{ trash?'移入时间':'最后更新' }}</th><th>操作</th></tr></thead>
      <tbody><tr v-for="record in records" :key="record.id">
        <td v-if="managing"><input type="checkbox" :aria-label="'选择记录 '+record.handover_date+' '+direction(record)+' '+record.id" :checked="selectedIds.includes(record.id)" :disabled="busy || stale || (!trash && record.can_delete!==true)" @change="selectRow(record.id,$event.target.checked)"></td>
        <td>{{ record.handover_date }}<small class="history-id">{{ record.id.slice(0,8) }}</small></td><td>{{ direction(record) }}</td><td>{{ D.modeLabel(D.modeFromRecord(record)) }} · {{ record.is_current?'常规交接':'独立记录' }}</td><td><span class="status-chip" :class="summaryTone(record.phase_label)">{{ record.phase_label }}</span></td><td>V{{ record.revision }} · 第 {{ record.round }} 轮</td><td>{{ record.checked }} / {{ record.total }}</td><td>{{ record.annotated }} 条</td><td>{{ timeText(trash?record.deleted_at:record.updated_at) }}</td>
        <td><button v-if="!trash" class="text-button" :disabled="busy" @click="emit('open',record.id)">查看记录 →</button><span v-else class="muted">恢复后可查看</span><small v-if="managing && !trash && !record.can_delete" class="history-blocked">{{ record.delete_reason || '暂不能移入回收站' }}</small></td>
      </tr></tbody></table></div>
    <p v-if="!records.length" class="empty-state">{{ busy?'正在读取…':trash?'回收站为空':'尚无交接记录' }}</p>
  </section>

  <AppModal v-if="review" :title="review.action==='restore'?'确认恢复记录':'确认移入回收站'" wide :close-disabled="busy" @close="emit('cancel')">
    <p>本次{{ review.action==='restore'?'恢复':'移入回收站' }} <strong>{{ review.records.length }}</strong> 条记录，请核对日期、交接方向和记录 ID。</p>
    <p v-if="review.action==='trash'" class="hint">记录可在回收站恢复；本轮未确认提醒会停止。已发送的企业微信消息不会撤回。</p>
    <p v-else class="hint">恢复仅让记录重新显示在历史列表，不会自动恢复提醒，也不会发送消息。</p>
    <div class="table-wrap history-review-list" tabindex="0" role="region" aria-label="待确认记录表格，可左右滚动"><table><thead><tr><th>交接日期</th><th>交接方向</th><th>记录 ID</th></tr></thead><tbody><tr v-for="record in review.records" :key="record.id"><td>{{ record.handover_date }}</td><td>{{ direction(record) }}</td><td><code>{{ record.id }}</code></td></tr></tbody></table></div>
    <div class="form-actions"><button class="button ghost" :disabled="busy" @click="emit('cancel')">取消</button><button class="button primary" :disabled="busy" @click="emit('confirm')">{{ busy?'正在处理…':review.action==='restore'?'确认恢复':'确认移入回收站' }}</button></div>
  </AppModal>
</template>

<style scoped>
.history-actions,.history-tabs,.history-manage-bar{display:flex;align-items:center;gap:10px;flex-wrap:wrap}.history-tabs{margin-bottom:12px}.history-manage-bar{margin:14px 0;padding:12px;background:#f4f7fb;border:1px solid #dce5f1;border-radius:8px;font-size:12px}.history-manage-bar label{display:flex;align-items:center;gap:8px}.history-manage-bar .button{margin-left:auto}.history-trash-button{color:#a21c36;background:#fff;border-color:#e3b8c2}.history-id{display:block;color:#7d8ca2;font-family:ui-monospace,monospace;font-size:10px}.history-blocked{display:block;white-space:normal;overflow-wrap:anywhere;max-width:200px;color:#956a27;font-size:11px}.history-review-list code{font-size:11px}.history-panel input[type=checkbox]{vertical-align:middle}@media(max-width:650px){.history-panel .section-heading{align-items:flex-start;flex-wrap:wrap}.history-actions{width:100%}}
</style>
