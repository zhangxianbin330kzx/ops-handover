<script setup>
import {onBeforeUnmount, onMounted, ref} from 'vue';
import {ElTable, ElTableColumn} from 'element-plus/es/components/table/index.mjs';
import 'element-plus/es/components/table/style/css.mjs';
import {changeTitle, executionMode, durationLabel} from '../domain/changes.js';
import {changeGroupTone, summaryTone} from '../domain/overview.js';

const props = defineProps({rows:Array, selectedId:String, emptyText:String, mode:String, canEdit:Boolean, selectedIds:Array});
const emit = defineEmits(['open','select']);
const table = ref(null), detailWidth = ref(0);
let resizeObserver, rafId;
onMounted(() => {
  const element = table.value.$el;
  detailWidth.value = element.clientWidth;
  resizeObserver = new ResizeObserver(([entry]) => {
    if (typeof cancelAnimationFrame === 'function') cancelAnimationFrame(rafId);
    if (typeof requestAnimationFrame === 'function') {
      rafId = requestAnimationFrame(() => { detailWidth.value = entry.contentRect.width; });
    } else {
      detailWidth.value = entry.contentRect.width;
    }
  });
  resizeObserver.observe(element);
});
onBeforeUnmount(() => { if (typeof cancelAnimationFrame === 'function') cancelAnimationFrame(rafId); resizeObserver?.disconnect(); });
function rowClass({row}) {
  return [row.checked?'checked':'', row.bad?'abnormal':'', row.id===props.selectedId?'active':''].join(' ');
}
</script>

<template>
  <ElTable
    ref="table" class="change-details-table" :data="rows" row-key="id" table-layout="fixed"
    scrollbar-always-on
    :expand-row-keys="selectedId?[selectedId]:[]"
    :row-class-name="rowClass" :empty-text="emptyText" @row-click="emit('open',$event)"
    aria-label="变更交接明细"
  >
    <ElTableColumn type="expand" width="1" min-width="1" class-name="change-expand-control">
      <template #default="{row}">
        <div :id="'change-detail-'+row.id" class="change-inline-detail" :style="{width:detailWidth?detailWidth+'px':'100%'}" @click.stop>
          <slot name="detail" :row="row" />
        </div>
      </template>
    </ElTableColumn>
    <ElTableColumn v-if="mode==='check'" label="选择" width="60">
      <template #default="{row}"><span @click.stop><input type="checkbox" :aria-label="'选择事项 '+row.reference" :checked="selectedIds.includes(row.id)" :disabled="!canEdit" @change="emit('select',row.id,$event.target.checked)"></span></template>
    </ElTableColumn>
    <ElTableColumn v-if="['check','review'].includes(mode)" label="核对" width="85">
      <template #default="{row}"><span class="status-chip" :class="row.checked?'success':'warning'">{{ row.checked?'已核对':'未核对' }}</span></template>
    </ElTableColumn>
    <ElTableColumn label="工单号 / 分组" min-width="180">
      <template #default="{row}">
        <div class="change-reference">
          <strong>{{ row.reference }}</strong>
          <div class="ref-badges">
            <span v-if="row.raw?.order_category_label" class="category-badge" :class="row.raw.order_category">{{ row.raw.order_category_label }}</span>
            <span v-if="row.raw?.group" class="status-chip" :class="changeGroupTone(row.raw.group_key)">{{ row.raw.group }}</span>
            <span class="execution-badge" :class="executionMode(row.raw?.mode).tone">{{ executionMode(row.raw?.mode).label }}</span>
            <span v-if="row.raw?.basic_info_missing" class="badge warn">缺基本信息</span>
            <span v-if="row.note?.trim()" class="workspace-note-marker">有批注</span>
          </div>
        </div>
      </template>
    </ElTableColumn>
    <ElTableColumn label="变更标题与系统 / 重点标识" min-width="255">
      <template #default="{row}">
        <div class="title-sys-cell">
          <span v-if="changeTitle(row.raw)" class="change-title">{{ changeTitle(row.raw) }}</span>
          <span v-else-if="row.id==='changes-empty'">{{ row.title }}</span>
          <span v-else class="muted">未提供</span>
          <div v-if="row.raw?.impact_badges?.length" class="row-impacts">
            <span
              v-for="badge in row.raw.impact_badges"
              :key="badge.key"
              class="impact-pill"
              :class="badge.tone"
              :title="badge.detail"
            >
              {{ badge.key==='head_office'?'🏛️ ':badge.key==='nucc'?'🌐 ':badge.key==='unionpay'?'💳 ':badge.key==='db_ddl'?'🗄️ ':'🔑 ' }}{{ badge.label }}
            </span>
            <span v-if="row.raw?.privilege_order_ids?.length" class="priv-id-chip">{{ row.raw.privilege_order_ids[0] }}</span>
          </div>
          <small v-if="row.raw?.ddl_detail" class="ddl-meta">DDL：{{ row.raw.ddl_detail }}</small>
          <small class="sys-meta">{{ row.system }} · 预计 {{ durationLabel(row.raw?.total_cost) }} · 执行人 {{ row.raw?.executer || '未提供' }}</small>
        </div>
      </template>
    </ElTableColumn>
    <ElTableColumn label="执行步骤进度（做到哪一步 / 未开始原因）" min-width="250">
      <template #default="{row}">
        <div v-if="row.id!=='changes-empty'" class="step-progress-cell">
          <div class="progress-head">
            <span class="bucket-badge" :class="row.raw?.execution_bucket || 'not_started'">{{ row.raw?.progress_stage_label || row.status }}</span>
            <b class="pct-val">{{ row.raw?.progress_percent ?? 0 }}%</b>
            <span v-if="row.raw?.atom_total" class="atom-chip">原子 {{ row.raw.atom_done }}/{{ row.raw.atom_total }}<template v-if="row.raw.atom_pending"> · 待执行 {{ row.raw.atom_pending }}</template></span>
            <span v-for="flag in (row.raw?.risk_flags || [])" :key="flag" class="risk-tag">{{ flag }}</span>
            <span v-if="row.raw?.correlated_count" class="corr-tag" title="同期同系统存在关联告警或生产事件">关联告警 {{ row.raw.correlated_count }}</span>
          </div>
          <div class="mini-bar"><span class="mini-fill" :class="row.raw?.execution_bucket || 'not_started'" :style="{width:(row.raw?.progress_percent ?? 0)+'%'}"></span></div>
          <p v-if="row.raw?.not_started_reason" class="not-started-line">未启原因：{{ row.raw.not_started_reason }}</p>
          <p v-else class="step-summary-text">{{ row.raw?.current_step_summary || '尚未记录步骤' }}</p>
          <p v-if="row.raw?.next_shift_action" class="next-action-line">接班动作：{{ row.raw.next_shift_action }}</p>
        </div>
        <span v-else class="muted">—</span>
      </template>
    </ElTableColumn>
    <ElTableColumn label="计划 / 状态" min-width="125">
      <template #default="{row}">
        <span class="status-chip" :class="summaryTone(row.status)">{{ row.status }}</span>
        <small v-if="row.raw?.plannedStartTime" class="plan-time">计划 {{ row.raw.plannedStartTime.slice(5, 16) }}</small>
        <small v-else-if="row.raw?.beginTime" class="plan-time">开始 {{ row.raw.beginTime.slice(5, 16) }}</small>
      </template>
    </ElTableColumn>
    <ElTableColumn label="详情 / 进度" width="84" fixed="right">
      <template #default="{row}"><button type="button" class="text-button" :data-detail-id="row.id" :aria-label="(selectedId===row.id?'收起详情 ':'展开详情 ')+row.reference" :aria-expanded="selectedId===row.id" :aria-controls="selectedId===row.id?'change-detail-'+row.id:undefined" @click.stop="emit('open',row)">{{ selectedId===row.id?'收起':'更新进度' }}</button></template>
    </ElTableColumn>
  </ElTable>
</template>

<style scoped>
.change-details-table {
  --el-table-text-color:#435c7d;
  --el-table-header-text-color:#687b94;
  --el-table-header-bg-color:#f4f7fb;
  --el-table-border-color:#e1e7f0;
  --el-table-row-hover-bg-color:#edf3fc;
  width:100%; min-width:0; border:1px solid #e1e7f0; border-radius:8px; font-size:13px;
}
.change-details-table :deep(.el-table__cell) { padding:13px 0; white-space:normal; }
.change-details-table :deep(.el-table__body td.el-table__cell) { transition:none; }
.change-details-table :deep(th.el-table__cell) { font-size:12px; }
.change-details-table :deep(.cell) { padding:0 10px; line-height:1.65; overflow-wrap:anywhere; }
.change-details-table :deep(.el-table__row) { cursor:pointer; }
.change-details-table :deep(.el-table__row.abnormal) { --el-table-tr-bg-color:#fff9f8; }
.change-details-table :deep(.el-table__row.checked) { --el-table-tr-bg-color:#f4faf6; }
.change-details-table :deep(.el-table__row.active) { --el-table-tr-bg-color:#edf3fc; }
.change-details-table :deep(.change-expand-control) { padding:0; border-inline:0; }
.change-details-table :deep(.change-expand-control .cell) { display:none; }
.change-details-table :deep(.el-table__expanded-cell) { padding:0; background:#f8fafc; }
.change-inline-detail { position:sticky; left:0; max-width:100%; box-sizing:border-box; padding:18px 20px; white-space:normal; }
.change-reference strong { display:block; margin-bottom:3px; font-size:13px; font-weight:600; }
.change-title { display:-webkit-box; -webkit-box-orient:vertical; -webkit-line-clamp:2; overflow:hidden; overflow-wrap:anywhere; color:#235a91; font-weight:600; }
.badge { font-size:12px; white-space:normal; }
.ref-badges { display:flex; flex-wrap:wrap; gap:4px; align-items:center; margin-top:3px; }
.title-sys-cell { display:grid; gap:4px; }
.sys-meta, .plan-time { display:block; font-size:11px; color:#6c7f98; margin-top:3px; }
.step-progress-cell { display:grid; gap:4px; }
.progress-head { display:flex; flex-wrap:wrap; align-items:center; gap:5px; font-size:11px; }
.bucket-badge { padding:1px 6px; border-radius:4px; font-weight:600; background:#edf2f8; color:#48607b; }
.bucket-badge.in_progress { background:#e7f1ff; color:#2460bd; }
.bucket-badge.risk_blocked { background:#ffeaee; color:#b5263e; }
.bucket-badge.not_started { background:#fff3db; color:#965b10; }
.bucket-badge.finished { background:#e8f7ef; color:#1f774d; }
.pct-val { color:#2d5ea6; font-variant-numeric:tabular-nums; }
.risk-tag { font-size:10px; padding:1px 5px; border-radius:4px; background:#ffe8ec; color:#b1243b; font-weight:600; }
.corr-tag { font-size:10px; padding:1px 5px; border-radius:4px; background:#fff0d9; color:#98570c; font-weight:600; }
.mini-bar { height:5px; border-radius:999px; background:#e6edf5; overflow:hidden; }
.mini-fill { display:block; height:100%; border-radius:999px; background:#3470c7; }
.mini-fill.risk_blocked { background:#c6334c; }
.mini-fill.not_started { background:#d6962a; }
.mini-fill.finished { background:#278a5e; }
.step-summary-text, .not-started-line, .next-action-line { margin:0; font-size:11.5px; line-height:1.45; color:#3d5572; }
.not-started-line { color:#91570e; }
.next-action-line { color:#235c9c; }
.category-badge { font-size:10.5px; padding:1px 6px; border-radius:4px; font-weight:600; background:#e8f1ff; color:#2255a6; }
.category-badge.release { background:#efe9ff; color:#5a3ca3; }
.atom-chip { font-size:10.5px; padding:1px 6px; border-radius:4px; background:#f1f5fb; color:#3d5878; font-variant-numeric:tabular-nums; }
.row-impacts { display:flex; flex-wrap:wrap; align-items:center; gap:4px; margin-top:2px; }
.impact-pill { font-size:10.5px; font-weight:600; padding:1px 6px; border-radius:4px; line-height:1.45; }
.impact-pill.org-hq { background:#f4e9ff; color:#6c22a6; border:1px solid #d9bff3; }
.impact-pill.org-nucc { background:#e6f7fa; color:#0c6475; border:1px solid #aae0ea; }
.impact-pill.org-cup { background:#e8f1ff; color:#1b4dad; border:1px solid #b9cff5; }
.impact-pill.db-ddl { background:#fff1e3; color:#b0490a; border:1px solid #f4c295; }
.impact-pill.db-normal { background:#fff6ec; color:#9a5b14; border:1px solid #efd3ad; }
.impact-pill.high-priv { background:#ffeaee; color:#b51f3b; border:1px solid #f3b8c4; }
.priv-id-chip { font-size:10px; font-family:ui-monospace,monospace; padding:1px 5px; border-radius:3px; background:#f5f0f2; color:#8f253c; }
.ddl-meta { display:block; font-size:11px; color:#9e470e; margin-top:1px; }
</style>
