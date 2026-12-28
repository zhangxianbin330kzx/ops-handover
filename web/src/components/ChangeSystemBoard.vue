<script setup>
import {computed, ref, watch} from 'vue';
import {request} from '../api.js';

const props = defineProps({
  board: {type: Object, required: true},
  recordId: {type: String, default: ''},
  selectedSystem: {type: String, default: ''},
  selectedCategory: {type: String, default: ''},
  selectedImpact: {type: String, default: ''},
  busy: Boolean,
  autoSummary: Boolean,
});
const emit = defineEmits(['select-system', 'select-category', 'select-impact']);

const viewMode = ref('cards');
const hideEmpty = ref(false);
const aiLoading = ref(false);
const aiError = ref('');
const aiResult = ref(null);
const copied = ref(false);

const totals = computed(() => props.board?.totals || {
  total_orders: props.board?.total || 0,
  change_count: 0,
  release_count: 0,
  completed_count: 0,
  in_progress_count: 0,
  not_started_count: 0,
  unfinished_count: 0,
  risk_blocked_count: 0,
  auto_count: 0,
  manual_count: 0,
  unknown_mode_count: 0,
  auto_percent: 0,
  atom_total: 0,
  atom_done: 0,
  atom_running: 0,
  atom_pending: 0,
  atom_failed: 0,
  atom_percent: 0,
  head_office_count: 0,
  nucc_count: 0,
  unionpay_count: 0,
  key_org_count: 0,
  db_ddl_count: 0,
  big_table_ddl_count: 0,
  high_privilege_count: 0,
  special_focus_count: 0,
});

const IMPACT_LABELS = {
  any_special: '全部重点高敏',
  key_org: '总行/网联/银联',
  head_office: '涉及总行',
  nucc: '涉及网联',
  unionpay: '涉及银联',
  db_ddl: '数据库/大表DDL',
  big_table_ddl: '大表DDL',
  high_privilege: '涉及高权申请',
};

function selectImpact(key) {
  emit('select-impact', props.selectedImpact === key ? '' : key);
}

const allSystems = computed(() => {
  const core = props.board?.core_systems || [];
  const others = (props.board?.other_systems || []).map(item => ({...item, isOther: true}));
  return [...core, ...others];
});

const visibleSystems = computed(() => {
  if (!hideEmpty.value) return allSystems.value;
  return allSystems.value.filter(item => item.total_orders > 0);
});

function toggleSystem(code, isOther = false) {
  const target = isOther ? 'OTHER' : code;
  emit('select-system', props.selectedSystem === target ? '' : target);
}

function selectCategory(cat) {
  emit('select-category', props.selectedCategory === cat ? '' : cat);
}

function atomSegmentWidth(sys, field) {
  const total = sys.atom_total || 0;
  if (!total) return '0%';
  return ((sys[field] || 0) * 100 / total).toFixed(1) + '%';
}

async function generateSummary() {
  if (!props.recordId || aiLoading.value) return;
  aiLoading.value = true;
  aiError.value = '';
  copied.value = false;
  try {
    aiResult.value = await request('/handovers/' + encodeURIComponent(props.recordId) + '/changes/ai-summary', {
      method: 'POST',
    });
  } catch (err) {
    aiError.value = err.message || '生成变更与发布汇总失败';
  } finally {
    aiLoading.value = false;
  }
}

async function copySummary() {
  if (!aiResult.value?.summary) return;
  try {
    await navigator.clipboard.writeText(aiResult.value.summary);
    copied.value = true;
    setTimeout(() => { copied.value = false; }, 2200);
  } catch {
    aiError.value = '浏览器未授予剪贴板权限，请手动全选复制。';
  }
}

watch(() => props.recordId, () => {
  aiResult.value = null;
  aiError.value = '';
  copied.value = false;
});

watch(() => props.autoSummary, value => {
  if (value && props.recordId && !aiResult.value && !aiLoading.value) {
    generateSummary();
  }
}, {immediate: true});
</script>

<template>
  <section class="change-system-board" aria-label="9 大核心系统变更与发布全景视图">
    <!-- Global KPI Strip -->
    <div class="csb-kpis">
      <div class="csb-kpi">
        <span class="kpi-label">本班变更与发布</span>
        <div class="kpi-main"><strong>{{ totals.total_orders }}</strong><span>单</span></div>
        <div class="kpi-sub">
          <span class="pill change">变更 <b>{{ totals.change_count }}</b></span>
          <span class="pill release">发布 <b>{{ totals.release_count }}</b></span>
        </div>
      </div>

      <div class="csb-kpi">
        <span class="kpi-label">执行状态分布</span>
        <div class="kpi-states">
          <span class="st done">已完成 <b>{{ totals.completed_count }}</b></span>
          <span class="st running">执行中 <b>{{ totals.in_progress_count }}</b></span>
          <span class="st pending">未开始 <b>{{ totals.not_started_count }}</b></span>
        </div>
        <div class="kpi-sub">
          <span>未完成合计 <b>{{ totals.unfinished_count }}</b> 单</span>
          <span v-if="totals.risk_blocked_count" class="risk-inline">阻塞/风险 {{ totals.risk_blocked_count }}</span>
        </div>
      </div>

      <div class="csb-kpi">
        <span class="kpi-label">自动化 vs 人工</span>
        <div class="kpi-main"><strong>{{ totals.auto_percent }}%</strong><span>自动化率</span></div>
        <div class="kpi-sub">
          <span class="pill auto">自动 <b>{{ totals.auto_count }}</b></span>
          <span class="pill manual">人工 <b>{{ totals.manual_count }}</b></span>
          <span v-if="totals.unknown_mode_count" class="pill muted-pill">未标注 <b>{{ totals.unknown_mode_count }}</b></span>
        </div>
      </div>

      <div class="csb-kpi atom-kpi">
        <span class="kpi-label">原子任务执行进度</span>
        <div class="kpi-main"><strong>{{ totals.atom_done }} / {{ totals.atom_total }}</strong><span>{{ totals.atom_percent }}%</span></div>
        <div class="atom-bar" aria-hidden="true">
          <span class="seg done" :style="{width: atomSegmentWidth(totals, 'atom_done')}"></span>
          <span class="seg running" :style="{width: atomSegmentWidth(totals, 'atom_running')}"></span>
          <span class="seg failed" :style="{width: atomSegmentWidth(totals, 'atom_failed')}"></span>
          <span class="seg pending" :style="{width: atomSegmentWidth(totals, 'atom_pending')}"></span>
        </div>
        <div class="kpi-sub">
          <span class="atom-done">已完成 {{ totals.atom_done }}</span>
          <span class="atom-run">执行中 {{ totals.atom_running }}</span>
          <span class="atom-wait">待执行 {{ totals.atom_pending }}</span>
          <span v-if="totals.atom_failed" class="atom-fail">失败 {{ totals.atom_failed }}</span>
        </div>
      </div>
    </div>

    <!-- Special High-Impact Quick-Spot Bar (Head Office / NUCC / UnionPay / Big-Table DDL / High Privilege) -->
    <section class="csb-impact-bar" aria-label="重点机构与高危操作快速识别">
      <div class="impact-group">
        <span class="impact-group-label">机构联动</span>
        <button type="button" class="imp-pill org-hq" :class="{active: selectedImpact==='head_office', zero: !totals.head_office_count}" @click="selectImpact('head_office')">
          🏛️ 涉及总行 <b>{{ totals.head_office_count || 0 }}</b>
        </button>
        <button type="button" class="imp-pill org-nucc" :class="{active: selectedImpact==='nucc', zero: !totals.nucc_count}" @click="selectImpact('nucc')">
          🌐 涉及网联 <b>{{ totals.nucc_count || 0 }}</b>
        </button>
        <button type="button" class="imp-pill org-cup" :class="{active: selectedImpact==='unionpay', zero: !totals.unionpay_count}" @click="selectImpact('unionpay')">
          💳 涉及银联 <b>{{ totals.unionpay_count || 0 }}</b>
        </button>
        <button type="button" class="imp-pill org-all" :class="{active: selectedImpact==='key_org', zero: !totals.key_org_count}" @click="selectImpact('key_org')">
          三机构合计 <b>{{ totals.key_org_count || 0 }}</b>
        </button>
      </div>
      <div class="impact-group">
        <span class="impact-group-label">高危操作</span>
        <button type="button" class="imp-pill db-ddl" :class="{active: selectedImpact==='db_ddl', zero: !totals.db_ddl_count}" @click="selectImpact('db_ddl')">
          🗄️ 数据库/大表DDL <b>{{ totals.db_ddl_count || 0 }}</b><small v-if="totals.big_table_ddl_count">（大表 {{ totals.big_table_ddl_count }}）</small>
        </button>
        <button type="button" class="imp-pill high-priv" :class="{active: selectedImpact==='high_privilege', zero: !totals.high_privilege_count}" @click="selectImpact('high_privilege')">
          🔑 涉及高权申请 <b>{{ totals.high_privilege_count || 0 }}</b>
        </button>
        <button type="button" class="imp-pill any-sp" :class="{active: selectedImpact==='any_special', zero: !totals.special_focus_count}" @click="selectImpact('any_special')">
          ⚡ 全部重点高敏 <b>{{ totals.special_focus_count || 0 }}</b>
        </button>
      </div>
    </section>

    <!-- AI Summary Panel -->
    <section class="csb-ai-panel" aria-label="AI 变更与发布交接汇总">
      <div class="ai-head">
        <div>
          <strong>✨ AI 变更与发布交接汇总</strong>
          <small>自动按 9 大核心系统汇总变更/发布数量、执行状态、自动化/人工与原子进度，便于接班人快速掌握全局</small>
        </div>
        <div class="ai-actions">
          <button v-if="aiResult?.summary" type="button" class="button ghost small" @click="copySummary">
            {{ copied ? '✓ 已复制汇总' : '一键复制汇总' }}
          </button>
          <button type="button" class="button primary small" :disabled="aiLoading || !recordId" @click="generateSummary">
            {{ aiLoading ? '正在生成汇总…' : aiResult ? '重新生成 AI 汇总' : '✨ 一键生成 AI 变更汇总' }}
          </button>
        </div>
      </div>
      <p v-if="aiError" class="error-message" role="alert">{{ aiError }}</p>
      <div v-if="aiResult" class="ai-body">
        <div class="ai-meta">
          <span class="ai-mode-badge" :class="aiResult.mode">
            {{ aiResult.mode === 'ai' ? '✨ AI 大模型生成 · ' + (aiResult.model || 'LLM') : '📊 统计引擎精准汇总' }}
          </span>
          <span v-if="aiResult.fallback_note" class="ai-note">{{ aiResult.fallback_note }}</span>
        </div>
        <pre class="ai-summary-text">{{ aiResult.summary }}</pre>
      </div>
    </section>

    <!-- View Controls & Quick Category Filters -->
    <div class="csb-toolbar">
      <div class="csb-title-group">
        <strong>9 大核心系统分类视图</strong>
        <div class="cat-pills" role="group" aria-label="按单据类型筛选">
          <button type="button" :class="{active: !selectedCategory}" @click="emit('select-category', '')">全部 ({{ totals.total_orders }})</button>
          <button type="button" :class="{active: selectedCategory === 'change'}" @click="selectCategory('change')">仅看变更 ({{ totals.change_count }})</button>
          <button type="button" :class="{active: selectedCategory === 'release'}" @click="selectCategory('release')">仅看发布 ({{ totals.release_count }})</button>
        </div>
        <span v-if="selectedSystem" class="active-sys-chip">
          已筛选系统：<b>{{ selectedSystem === 'OTHER' ? '其他系统' : selectedSystem }}</b>
          <button type="button" aria-label="清除系统筛选" @click="emit('select-system', '')">×</button>
        </span>
        <span v-if="selectedImpact" class="active-sys-chip impact-chip">
          重点筛选：<b>{{ IMPACT_LABELS[selectedImpact] || selectedImpact }}</b>
          <button type="button" aria-label="清除重点筛选" @click="emit('select-impact', '')">×</button>
        </span>
      </div>
      <div class="csb-view-controls">
        <label class="hide-empty-toggle"><input v-model="hideEmpty" type="checkbox"> 仅看有工单系统</label>
        <div class="segmented" role="group" aria-label="视图切换">
          <button type="button" :class="{selected: viewMode === 'cards'}" @click="viewMode = 'cards'">卡片视图</button>
          <button type="button" :class="{selected: viewMode === 'table'}" @click="viewMode = 'table'">汇总表格</button>
        </div>
      </div>
    </div>

    <!-- Card Matrix View -->
    <div v-if="viewMode === 'cards'" class="sys-cards-grid">
      <button
        v-for="sys in visibleSystems"
        :key="sys.system"
        type="button"
        class="sys-card"
        :class="{
          empty: !sys.total_orders,
          active: selectedSystem === (sys.isOther ? 'OTHER' : sys.system),
          risk: sys.risk_blocked_count > 0,
        }"
        @click="toggleSystem(sys.system, sys.isOther)"
      >
        <header class="sys-card-head">
          <span class="sys-code">{{ sys.system }}</span>
          <span v-if="sys.risk_blocked_count" class="sys-risk-pill">风险 {{ sys.risk_blocked_count }}</span>
          <span class="sys-total">{{ sys.total_orders }} 单</span>
        </header>

        <template v-if="sys.total_orders">
          <div class="sys-row types">
            <span class="tag change">变更 <b>{{ sys.change_count }}</b></span>
            <span class="tag release">发布 <b>{{ sys.release_count }}</b></span>
            <span class="mode-pair">自动 <b>{{ sys.auto_count }}</b> · 人工 <b>{{ sys.manual_count }}</b></span>
          </div>

          <div class="sys-row states">
            <span class="st done">完成 <b>{{ sys.completed_count }}</b></span>
            <span class="st running">执行中 <b>{{ sys.in_progress_count }}</b></span>
            <span class="st pending">未开始 <b>{{ sys.not_started_count }}</b></span>
            <span class="st unfin">未完成 <b>{{ sys.unfinished_count }}</b></span>
          </div>

          <div v-if="sys.special_focus_count" class="sys-row impacts">
            <span v-if="sys.head_office_count" class="mini-imp org-hq">🏛️总行 {{ sys.head_office_count }}</span>
            <span v-if="sys.nucc_count" class="mini-imp org-nucc">🌐网联 {{ sys.nucc_count }}</span>
            <span v-if="sys.unionpay_count" class="mini-imp org-cup">💳银联 {{ sys.unionpay_count }}</span>
            <span v-if="sys.db_ddl_count" class="mini-imp db-ddl">🗄️{{ sys.big_table_ddl_count ? '大表DDL ' + sys.big_table_ddl_count : 'DB ' + sys.db_ddl_count }}</span>
            <span v-if="sys.high_privilege_count" class="mini-imp high-priv">🔑高权 {{ sys.high_privilege_count }}</span>
          </div>

          <div class="sys-atom-box">
            <div class="sys-atom-head">
              <span>原子任务 <b>{{ sys.atom_done }}/{{ sys.atom_total }}</b></span>
              <span class="atom-detail">
                待执行 <b>{{ sys.atom_pending }}</b>
                <template v-if="sys.atom_running"> · 执行中 {{ sys.atom_running }}</template>
                <template v-if="sys.atom_failed"> · 失败 {{ sys.atom_failed }}</template>
              </span>
            </div>
            <div class="atom-bar compact" aria-hidden="true">
              <span class="seg done" :style="{width: atomSegmentWidth(sys, 'atom_done')}"></span>
              <span class="seg running" :style="{width: atomSegmentWidth(sys, 'atom_running')}"></span>
              <span class="seg failed" :style="{width: atomSegmentWidth(sys, 'atom_failed')}"></span>
              <span class="seg pending" :style="{width: atomSegmentWidth(sys, 'atom_pending')}"></span>
            </div>
          </div>
        </template>
        <p v-else class="sys-idle">本班无变更与发布</p>
      </button>
    </div>

    <!-- Summary Table View -->
    <div v-else class="sys-table-wrap">
      <table class="sys-summary-table">
        <thead>
          <tr>
            <th>核心系统</th>
            <th>总单</th>
            <th>变更/发布</th>
            <th>完成</th>
            <th>执行中</th>
            <th>未启/未完</th>
            <th>自动/人工</th>
            <th>重点识别（总行/网联/银联 · DDL · 高权）</th>
            <th>原子任务（完/进/待）</th>
          </tr>
        </thead>
        <tbody>
          <tr
            v-for="sys in visibleSystems"
            :key="sys.system"
            :class="{
              empty: !sys.total_orders,
              selected: selectedSystem === (sys.isOther ? 'OTHER' : sys.system),
              risk: sys.risk_blocked_count > 0,
            }"
            @click="toggleSystem(sys.system, sys.isOther)"
          >
            <td><strong>{{ sys.system }}</strong><span v-if="sys.risk_blocked_count" class="tbl-risk">险{{ sys.risk_blocked_count }}</span></td>
            <td><strong>{{ sys.total_orders }}</strong></td>
            <td>变{{ sys.change_count }} / 发{{ sys.release_count }}</td>
            <td class="num done">{{ sys.completed_count }}</td>
            <td class="num running">{{ sys.in_progress_count }}</td>
            <td class="num pending">{{ sys.not_started_count }} / <span class="unfin">{{ sys.unfinished_count }}</span></td>
            <td>自{{ sys.auto_count }} / 人{{ sys.manual_count }}</td>
            <td>
              <div v-if="sys.special_focus_count" class="tbl-impacts">
                <span v-if="sys.head_office_count" class="mini-imp org-hq">总行{{ sys.head_office_count }}</span>
                <span v-if="sys.nucc_count" class="mini-imp org-nucc">网联{{ sys.nucc_count }}</span>
                <span v-if="sys.unionpay_count" class="mini-imp org-cup">银联{{ sys.unionpay_count }}</span>
                <span v-if="sys.db_ddl_count" class="mini-imp db-ddl">{{ sys.big_table_ddl_count ? '大表DDL'+sys.big_table_ddl_count : 'DB'+sys.db_ddl_count }}</span>
                <span v-if="sys.high_privilege_count" class="mini-imp high-priv">高权{{ sys.high_privilege_count }}</span>
              </div>
              <span v-else class="muted">—</span>
            </td>
            <td>
              <div class="tbl-atom">
                <span><b>{{ sys.atom_done }}</b>/{{ sys.atom_running }}/<b>{{ sys.atom_pending }}</b><template v-if="sys.atom_failed">/<b class="atom-fail">败{{ sys.atom_failed }}</b></template>（共{{ sys.atom_total }}）</span>
              </div>
            </td>
          </tr>
        </tbody>
        <tfoot>
          <tr>
            <td><strong>合计</strong></td>
            <td><strong>{{ totals.total_orders }}</strong></td>
            <td>变{{ totals.change_count }} / 发{{ totals.release_count }}</td>
            <td class="num done">{{ totals.completed_count }}</td>
            <td class="num running">{{ totals.in_progress_count }}</td>
            <td class="num pending">{{ totals.not_started_count }} / {{ totals.unfinished_count }}</td>
            <td>自{{ totals.auto_count }} / 人{{ totals.manual_count }}</td>
            <td>
              <div class="tbl-impacts">
                <span v-if="totals.head_office_count" class="mini-imp org-hq">总行{{ totals.head_office_count }}</span>
                <span v-if="totals.nucc_count" class="mini-imp org-nucc">网联{{ totals.nucc_count }}</span>
                <span v-if="totals.unionpay_count" class="mini-imp org-cup">银联{{ totals.unionpay_count }}</span>
                <span v-if="totals.db_ddl_count" class="mini-imp db-ddl">DDL{{ totals.db_ddl_count }}</span>
                <span v-if="totals.high_privilege_count" class="mini-imp high-priv">高权{{ totals.high_privilege_count }}</span>
                <span v-if="!totals.special_focus_count" class="muted">无</span>
              </div>
            </td>
            <td><b>{{ totals.atom_done }}</b>/{{ totals.atom_running }}/<b>{{ totals.atom_pending }}</b>（共{{ totals.atom_total }}）</td>
          </tr>
        </tfoot>
      </table>
    </div>
  </section>
</template>

<style scoped>
.change-system-board { display: grid; gap: 12px; margin-bottom: 16px; }
.csb-kpis { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 10px; }
.csb-kpi { background: #f8fbff; border: 1px solid #d9e4f2; border-radius: 9px; padding: 10px 12px; display: grid; gap: 5px; }
.kpi-label { font-size: 11px; color: #647891; font-weight: 600; }
.kpi-main { display: flex; align-items: baseline; gap: 5px; }
.kpi-main strong { font-size: 21px; color: #1d3c68; font-variant-numeric: tabular-nums; line-height: 1.2; }
.kpi-main span { font-size: 11.5px; color: #677b94; }
.kpi-states { display: flex; flex-wrap: wrap; gap: 6px; font-size: 12px; }
.kpi-sub { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; font-size: 11px; color: #5b708b; }
.pill { padding: 1px 6px; border-radius: 4px; font-size: 11px; background: #eef3fa; color: #36577f; }
.pill.change { background: #e8f1ff; color: #2458a8; }
.pill.release { background: #efeaff; color: #5d3fa3; }
.pill.auto { background: #e7f6ee; color: #1e744b; }
.pill.manual { background: #fff4df; color: #965d10; }
.pill.muted-pill { background: #eff2f6; color: #6a7c93; }
.risk-inline { padding: 1px 6px; border-radius: 4px; background: #ffe8ec; color: #b5263e; font-weight: 600; }
.st { font-size: 11px; padding: 1px 5px; border-radius: 4px; }
.st.done { background: #e8f7ef; color: #1f744a; }
.st.running { background: #e7f1ff; color: #245db5; }
.st.pending { background: #fff4de; color: #965c0e; }
.st.unfin { background: #f1f4f9; color: #465d7a; }

.atom-bar { height: 7px; border-radius: 999px; background: #e4ecf5; overflow: hidden; display: flex; }
.atom-bar.compact { height: 5px; }
.atom-bar .seg { display: block; height: 100%; }
.atom-bar .seg.done { background: #268a5d; }
.atom-bar .seg.running { background: #3372cf; }
.atom-bar .seg.failed { background: #c53048; }
.atom-bar .seg.pending { background: #e0b25c; }
.atom-done { color: #1e744b; font-weight: 600; }
.atom-run { color: #245db5; }
.atom-wait { color: #965c0e; font-weight: 600; }
.atom-fail { color: #b5263e; font-weight: 600; }

.csb-ai-panel { background: linear-gradient(135deg, #f5f9ff 0%, #f7f6ff 100%); border: 1px solid #cdddf5; border-radius: 10px; padding: 11px 14px; display: grid; gap: 9px; }
.ai-head { display: flex; justify-content: space-between; align-items: center; gap: 10px; flex-wrap: wrap; }
.ai-head strong { display: block; font-size: 13.5px; color: #1e3d6b; }
.ai-head small { display: block; font-size: 11.5px; color: #637792; margin-top: 2px; }
.ai-actions { display: flex; gap: 8px; flex-wrap: wrap; }
.ai-body { background: #fff; border: 1px solid #dce6f4; border-radius: 8px; padding: 10px 12px; display: grid; gap: 7px; }
.ai-meta { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; font-size: 11px; }
.ai-mode-badge { padding: 2px 8px; border-radius: 999px; font-weight: 600; }
.ai-mode-badge.ai { background: #e8f3ff; color: #1d58b2; }
.ai-mode-badge.rule { background: #fff4df; color: #8c560d; }
.ai-note { color: #6e8099; }
.ai-summary-text { margin: 0; white-space: pre-wrap; font-family: inherit; font-size: 12.5px; line-height: 1.75; color: #243b57; }

.csb-toolbar { display: flex; justify-content: space-between; align-items: center; gap: 10px; flex-wrap: wrap; }
.csb-title-group { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; font-size: 13px; color: #243d5e; }
.cat-pills { display: inline-flex; gap: 5px; flex-wrap: wrap; }
.cat-pills button { border: 1px solid #d4dfed; background: #fff; color: #4a6280; border-radius: 999px; padding: 3px 10px; font-size: 11.5px; cursor: pointer; }
.cat-pills button.active { background: #2c62bc; border-color: #2c62bc; color: #fff; font-weight: 600; }
.active-sys-chip { display: inline-flex; align-items: center; gap: 6px; padding: 2px 8px; border-radius: 999px; background: #e7f1ff; color: #1f55ab; font-size: 11.5px; }
.active-sys-chip button { border: 0; background: none; color: inherit; cursor: pointer; font-weight: 700; padding: 0 2px; }
.csb-view-controls { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
.hide-empty-toggle { display: inline-flex; align-items: center; gap: 5px; font-size: 11.5px; color: #5f738d; }

.sys-cards-grid { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 9px; }
.sys-card { text-align: left; background: #fff; border: 1px solid #d8e3f0; border-radius: 9px; padding: 10px 11px; display: grid; gap: 7px; cursor: pointer; transition: border-color .15s, box-shadow .15s, transform .15s; font: inherit; }
.sys-card:hover { border-color: #6c97d4; box-shadow: 0 4px 12px #244a7d18; transform: translateY(-1px); }
.sys-card.active { border-color: #2860bc; box-shadow: 0 0 0 2px #2860bc30; background: #f6faff; }
.sys-card.risk { border-left: 3px solid #c53048; }
.sys-card.empty { background: #fafbfd; border-style: dashed; opacity: .78; }
.sys-card-head { display: flex; align-items: center; gap: 6px; }
.sys-code { font-size: 14px; font-weight: 700; color: #1d3c68; letter-spacing: .3px; }
.sys-risk-pill { font-size: 10px; padding: 1px 5px; border-radius: 4px; background: #ffe8ec; color: #b5263e; font-weight: 600; }
.sys-total { margin-left: auto; font-size: 12px; font-weight: 650; color: #2b5da8; background: #edf4ff; padding: 1px 7px; border-radius: 999px; }
.sys-card.empty .sys-total { background: #eef1f6; color: #7a8ba1; }
.sys-row { display: flex; flex-wrap: wrap; align-items: center; gap: 5px; font-size: 11px; }
.sys-row .tag { padding: 1px 6px; border-radius: 4px; }
.sys-row .tag.change { background: #edf4ff; color: #2458a8; }
.sys-row .tag.release { background: #f2edff; color: #5d3fa3; }
.mode-pair { margin-left: auto; color: #5e738d; font-size: 11px; }
.sys-atom-box { display: grid; gap: 4px; padding-top: 4px; border-top: 1px dashed #e6edf5; }
.sys-atom-head { display: flex; justify-content: space-between; align-items: baseline; gap: 6px; font-size: 11px; color: #435c7c; flex-wrap: wrap; }
.atom-detail { font-size: 10.5px; color: #7b5212; }
.sys-idle { margin: 2px 0 0; font-size: 11.5px; color: #8797ac; }

.sys-table-wrap { overflow-x: auto; border: 1px solid #dce5f0; border-radius: 9px; background: #fff; }
.sys-summary-table { width: 100%; border-collapse: collapse; font-size: 12px; }
.sys-summary-table th, .sys-summary-table td { padding: 7px 8px; border-bottom: 1px solid #edf1f7; text-align: left; white-space: nowrap; }
.sys-summary-table th { background: #f4f7fb; color: #5f728c; font-weight: 600; font-size: 11px; }
.sys-summary-table tbody tr { cursor: pointer; }
.sys-summary-table tbody tr:hover { background: #f2f7ff; }
.sys-summary-table tbody tr.selected { background: #e8f2ff; }
.sys-summary-table tbody tr.empty { color: #8c9cb0; }
.sys-summary-table tfoot td { background: #f7fafe; border-top: 2px solid #d5e0ee; border-bottom: 0; font-weight: 600; }
.sys-summary-table .num { font-variant-numeric: tabular-nums; font-weight: 600; }
.sys-summary-table .num.done { color: #1f744a; }
.sys-summary-table .num.running { color: #245db5; }
.sys-summary-table .num.pending { color: #965c0e; }
.sys-summary-table .num.unfin { color: #445a76; }
.tbl-risk { margin-left: 4px; font-size: 10px; padding: 1px 4px; border-radius: 3px; background: #ffe8ec; color: #b5263e; font-weight: 600; }

.csb-impact-bar { display: flex; flex-wrap: wrap; align-items: center; gap: 8px 14px; padding: 9px 12px; background: #fffcf7; border: 1px solid #ebd7b7; border-radius: 9px; }
.impact-group { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; }
.impact-group-label { font-size: 11px; font-weight: 700; color: #785521; margin-right: 2px; }
.imp-pill { display: inline-flex; align-items: center; gap: 4px; padding: 4px 10px; border-radius: 999px; border: 1px solid #d7dfeb; background: #fff; font-size: 11.5px; font-weight: 600; cursor: pointer; transition: transform .12s, box-shadow .12s; }
.imp-pill b { font-variant-numeric: tabular-nums; }
.imp-pill small { font-weight: 500; opacity: .88; }
.imp-pill:hover { transform: translateY(-1px); box-shadow: 0 2px 6px #1e3d6b18; }
.imp-pill.zero { opacity: .55; }
.imp-pill.org-hq { border-color: #d8bdf2; background: #f8f1ff; color: #6e24a8; }
.imp-pill.org-hq.active { background: #6e24a8; border-color: #6e24a8; color: #fff; }
.imp-pill.org-nucc { border-color: #a8dce6; background: #ebf9fc; color: #0e6678; }
.imp-pill.org-nucc.active { background: #0e6678; border-color: #0e6678; color: #fff; }
.imp-pill.org-cup { border-color: #b7cef5; background: #edf4ff; color: #1d4fb0; }
.imp-pill.org-cup.active { background: #1d4fb0; border-color: #1d4fb0; color: #fff; }
.imp-pill.org-all { border-color: #c8d2e3; background: #f4f7fc; color: #365173; }
.imp-pill.org-all.active { background: #365173; border-color: #365173; color: #fff; }
.imp-pill.db-ddl { border-color: #f3c194; background: #fff3e6; color: #b0490a; }
.imp-pill.db-ddl.active { background: #b84a08; border-color: #b84a08; color: #fff; }
.imp-pill.high-priv { border-color: #f1b6c1; background: #ffedf0; color: #b51f3b; }
.imp-pill.high-priv.active { background: #b51f3b; border-color: #b51f3b; color: #fff; }
.imp-pill.any-sp { border-color: #e6c68a; background: #fff8e6; color: #8c5508; }
.imp-pill.any-sp.active { background: #8c5508; border-color: #8c5508; color: #fff; }
.active-sys-chip.impact-chip { background: #fff1db; color: #8f4c09; }
.sys-row.impacts, .tbl-impacts { display: flex; flex-wrap: wrap; gap: 4px; }
.mini-imp { font-size: 10px; font-weight: 600; padding: 1px 5px; border-radius: 4px; line-height: 1.45; }
.mini-imp.org-hq { background: #f4e9ff; color: #6c22a6; }
.mini-imp.org-nucc { background: #e6f7fa; color: #0c6475; }
.mini-imp.org-cup { background: #e8f1ff; color: #1b4dad; }
.mini-imp.db-ddl { background: #fff0e0; color: #b0490a; border: 1px solid #f4c89e; }
.mini-imp.high-priv { background: #ffe8ec; color: #b51f3b; border: 1px solid #f4bcc7; }

@media (max-width: 980px) {
  .csb-kpis { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .sys-cards-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
@media (max-width: 600px) {
  .csb-kpis { grid-template-columns: 1fr; }
  .sys-cards-grid { grid-template-columns: 1fr; }
}
</style>
