<script setup>
import {computed, reactive, ref, watch} from 'vue';
import {request} from '../api.js';

const props = defineProps({
  raw: {type: Object, required: true},
  editable: {type: Boolean, default: true},
  actor: {type: String, default: ''},
});
const emit = defineEmits(['saved']);

const STAGES = [
  {key: 'not_started', label: '未开始', pct: 0},
  {key: 'preparing', label: '准备检查', pct: 20},
  {key: 'executing', label: '变更执行', pct: 55},
  {key: 'verifying', label: '业务验证', pct: 80},
  {key: 'observing', label: '观察收口', pct: 92},
  {key: 'completed', label: '已完成', pct: 100},
  {key: 'rolled_back', label: '已回滚', pct: 100},
  {key: 'delayed', label: '已延期/取消', pct: 0},
];
const NOT_STARTED_CHIPS = [
  '未到计划窗口',
  '待审批/预审',
  '等待前置批次',
  '等待关联变更',
  '业务方暂缓',
  '已延期未启动',
];
const STEP_STATUS_LABELS = {
  done: '已完成',
  running: '执行中',
  failed: '失败',
  pending: '待执行',
  skipped: '已跳过',
};

const saving = ref(false);
const error = ref('');
const okMsg = ref('');
const editingSteps = ref(false);

const form = reactive({
  stage: 'not_started',
  current_step_note: '',
  not_started_reason: '',
  next_shift_action: '',
  rollback_ready: false,
  steps: [],
  involves_head_office: false,
  involves_nucc: false,
  involves_unionpay: false,
  involves_db_ddl: false,
  is_big_table_ddl: false,
  involves_high_privilege: false,
  privilege_order_id: '',
  ddl_detail: '',
  impact_note: '',
});

function syncFromRaw(row) {
  if (!row) return;
  form.stage = row.progress_stage || 'not_started';
  form.current_step_note = '';
  if (row.progress_manual && row.current_step_summary && !row.steps?.length) {
    form.current_step_note = row.current_step_summary;
  }
  form.not_started_reason = row.not_started_reason || '';
  form.next_shift_action = row.next_shift_action || '';
  form.rollback_ready = Boolean(row.rollback_ready);
  form.involves_head_office = Boolean(row.involves_head_office);
  form.involves_nucc = Boolean(row.involves_nucc);
  form.involves_unionpay = Boolean(row.involves_unionpay);
  form.involves_db_ddl = Boolean(row.involves_db_ddl);
  form.is_big_table_ddl = Boolean(row.is_big_table_ddl);
  form.involves_high_privilege = Boolean(row.involves_high_privilege);
  form.privilege_order_id = (row.privilege_order_ids && row.privilege_order_ids[0]) || '';
  form.ddl_detail = row.ddl_detail || '';
  form.impact_note = row.impact_note || '';
  form.steps = Array.isArray(row.steps)
    ? row.steps.map((s, idx) => ({
        seq: s.seq || idx + 1,
        name: s.name || `步骤 ${idx + 1}`,
        status: s.status || 'pending',
        mode: s.mode || '',
        executor: s.executor || '',
        startTime: s.startTime || '',
        endTime: s.endTime || '',
        note: s.note || '',
      }))
    : [];
  error.value = '';
  okMsg.value = '';
}

watch(() => props.raw, syncFromRaw, {immediate: true});

const showNotStarted = computed(() => ['not_started', 'delayed'].includes(form.stage));
const orderId = computed(() => props.raw?.orderId || '');
const riskFlags = computed(() => props.raw?.risk_flags || []);
const correlated = computed(() => props.raw?.correlated_incidents || []);

function cycleStepStatus(step) {
  if (!props.editable) return;
  const order = ['pending', 'running', 'done', 'failed', 'skipped'];
  const next = order[(order.indexOf(step.status) + 1) % order.length];
  step.status = next;
}

function addStep() {
  form.steps.push({
    seq: form.steps.length + 1,
    name: `步骤 ${form.steps.length + 1}`,
    status: 'pending',
    mode: props.raw?.mode || 'MANUAL',
    executor: props.raw?.executer || '',
    startTime: '',
    endTime: '',
    note: '',
  });
}

function removeStep(idx) {
  form.steps.splice(idx, 1);
  form.steps.forEach((s, i) => { s.seq = i + 1; });
}

async function saveProgress() {
  if (!orderId.value || saving.value) return;
  saving.value = true;
  error.value = '';
  okMsg.value = '';
  try {
    await request('/changes/' + encodeURIComponent(orderId.value) + '/progress', {
      method: 'PUT',
      body: {
        stage: form.stage,
        current_step_note: form.current_step_note,
        not_started_reason: showNotStarted.value ? form.not_started_reason : '',
        next_shift_action: form.next_shift_action,
        rollback_ready: form.rollback_ready,
        updated_by: props.actor || '值班员',
        steps: form.steps.length ? form.steps : undefined,
        impacts: {
          involves_head_office: form.involves_head_office,
          involves_nucc: form.involves_nucc,
          involves_unionpay: form.involves_unionpay,
          involves_db_ddl: form.involves_db_ddl || form.is_big_table_ddl,
          is_big_table_ddl: form.is_big_table_ddl,
          involves_high_privilege: form.involves_high_privilege,
          privilege_order_id: form.privilege_order_id,
          ddl_detail: form.ddl_detail,
          impact_note: form.impact_note,
        },
      },
    });
    okMsg.value = '变更步骤进度已保存，跨班交接自动继承。';
    emit('saved');
  } catch (err) {
    error.value = err.message || '保存变更进度失败';
  } finally {
    saving.value = false;
  }
}
</script>

<template>
  <section class="change-tracker" aria-label="变更执行进度与交接指引">
    <header class="tracker-head">
      <div class="tracker-title">
        <strong>执行步骤进度（白班 / 晚班双班继承）</strong>
        <span class="pct-pill">{{ raw.progress_percent ?? 0 }}%</span>
        <span class="stage-pill" :class="raw.execution_bucket">{{ raw.progress_stage_label || '未开始' }}</span>
        <span v-for="flag in riskFlags" :key="flag" class="risk-pill">{{ flag }}</span>
      </div>
      <small v-if="raw.progress_updated_at" class="muted">最近更新：{{ raw.progress_updated_by || '值班员' }} · {{ raw.progress_updated_at.slice(0, 16).replace('T', ' ') }}</small>
    </header>

    <div class="progress-bar-wrap" aria-hidden="true">
      <div class="progress-bar-fill" :class="raw.execution_bucket" :style="{width: (raw.progress_percent ?? 0) + '%'}"></div>
    </div>
    <p class="step-summary-line">
      <strong>当前进展：</strong>{{ raw.current_step_summary || '尚未开始' }}
      <span v-if="raw.plannedStartTime" class="plan-window"> · 计划窗口：{{ raw.plannedStartTime }} ~ {{ raw.plannedEndTime || '未提供' }}</span>
      <span v-if="raw.elapsed_minutes != null" class="plan-window"> · 已耗时 {{ raw.elapsed_minutes }} 分钟</span>
    </p>

    <!-- Visual Step Pipeline -->
    <div v-if="form.steps.length" class="step-pipeline">
      <div class="pipeline-head">
        <span>变更步骤流水线（共 {{ form.steps.length }} 步）</span>
        <button v-if="editable" type="button" class="text-button" @click="editingSteps = !editingSteps">{{ editingSteps ? '完成步骤编辑' : '调整步骤状态 / 新增步骤' }}</button>
      </div>
      <ol class="step-list">
        <li v-for="(step, idx) in form.steps" :key="idx" class="step-item" :class="step.status">
          <button
            type="button"
            class="step-dot"
            :disabled="!editable"
            :title="editable ? '点击切换步骤状态' : STEP_STATUS_LABELS[step.status]"
            @click="cycleStepStatus(step)"
          >
            {{ step.status === 'done' ? '✓' : step.status === 'failed' ? '!' : step.status === 'running' ? '▶' : step.seq }}
          </button>
          <div class="step-body">
            <div class="step-top">
              <input v-if="editingSteps && editable" v-model="step.name" class="step-name-input" maxlength="120" />
              <strong v-else>{{ step.name }}</strong>
              <span class="step-badge" :class="step.status">{{ STEP_STATUS_LABELS[step.status] || step.status }}</span>
              <span v-if="step.mode" class="step-mode">{{ step.mode === 'AUTO' ? '自动' : '手动' }}</span>
              <span v-if="step.executor" class="muted">{{ step.executor }}</span>
              <button v-if="editingSteps && editable" type="button" class="text-button danger-link" @click="removeStep(idx)">删除</button>
            </div>
            <div v-if="step.startTime || step.note" class="step-meta">
              <span v-if="step.startTime">{{ step.startTime }}<template v-if="step.endTime"> → {{ step.endTime }}</template></span>
              <span v-if="step.note">{{ step.note }}</span>
            </div>
          </div>
        </li>
      </ol>
      <button v-if="editingSteps && editable" type="button" class="button ghost small" @click="addStep">＋ 添加步骤</button>
    </div>
    <div v-else-if="editable" class="empty-steps-row">
      <span class="muted">上游变更系统未返回细分步骤，可下方选择阶段或手动补充步骤。</span>
      <button type="button" class="text-button" @click="addStep(); editingSteps = true">＋ 手动拆解步骤</button>
    </div>

    <!-- Correlated incidents (B5) -->
    <div v-if="correlated.length" class="correlated-box">
      <strong>⚠️ 同系统时空关联告警/事件（{{ raw.correlated_count }} 条 · 请核对是否由本变更引发）</strong>
      <ul>
        <li v-for="(inc, i) in correlated" :key="i">
          <span class="inc-kind" :class="inc.kind">{{ inc.kind === 'event' ? '生产事件' : '大屏告警' }}</span>
          <code>{{ inc.key }}</code>
          <span>{{ inc.title }}</span>
          <small class="muted">{{ inc.status }} · {{ inc.time }}</small>
        </li>
      </ul>
    </div>

    <!-- Stage & Handover Action Editor -->
    <form v-if="editable" class="tracker-form" @submit.prevent="saveProgress">
      <div class="stage-picker" role="group" aria-label="执行阶段">
        <label class="field-title">执行阶段</label>
        <div class="stage-chips">
          <button
            v-for="s in STAGES"
            :key="s.key"
            type="button"
            class="stage-chip"
            :class="{active: form.stage === s.key}"
            @click="form.stage = s.key"
          >
            {{ s.label }}
          </button>
        </div>
      </div>

      <div v-if="showNotStarted" class="not-started-box">
        <label class="field-title">未开始 / 延期原因（接班人可一眼知晓为何未启动）</label>
        <div class="reason-chips">
          <button
            v-for="chip in NOT_STARTED_CHIPS"
            :key="chip"
            type="button"
            class="reason-chip"
            :class="{active: form.not_started_reason === chip}"
            @click="form.not_started_reason = chip"
          >
            {{ chip }}
          </button>
        </div>
        <input v-model="form.not_started_reason" maxlength="200" placeholder="或手动输入具体原因，如：等待日终批次完成后启动" />
      </div>

      <div class="tracker-grid">
        <label>
          当前步骤备注（选填）
          <input v-model="form.current_step_note" maxlength="500" placeholder="例如：灰度验证中，预计 22:30 全量发布" />
        </label>
        <label>
          接班人待办动作（选填）
          <input v-model="form.next_shift_action" maxlength="1000" placeholder="例如：22:00 核对订单成功率无异常后点击收口" />
        </label>
      </div>

      <div class="impact-editor-box">
        <label class="field-title">重点机构与高危操作标记（自动识别 + 支持手工勾选，跨班继承）</label>
        <div class="impact-checks">
          <label class="checkbox-inline"><input v-model="form.involves_head_office" type="checkbox" /> 🏛️ 涉及总行</label>
          <label class="checkbox-inline"><input v-model="form.involves_nucc" type="checkbox" /> 🌐 涉及网联</label>
          <label class="checkbox-inline"><input v-model="form.involves_unionpay" type="checkbox" /> 💳 涉及银联</label>
          <label class="checkbox-inline"><input v-model="form.is_big_table_ddl" type="checkbox" @change="form.is_big_table_ddl && (form.involves_db_ddl = true)" /> 🗄️ 数据库（大表DDL）</label>
          <label class="checkbox-inline"><input v-model="form.involves_db_ddl" type="checkbox" /> 涉及一般数据库</label>
          <label class="checkbox-inline"><input v-model="form.involves_high_privilege" type="checkbox" /> 🔑 涉及高权申请</label>
        </div>
        <div class="tracker-grid">
          <label>
            DDL 涉及表 / 对象（选填）
            <input v-model="form.ddl_detail" maxlength="200" placeholder="如 t_order_core (1.8亿行) 在线加索引" />
          </label>
          <label>
            关联高权单号（选填<template v-if="raw.system_rights_count"> · 本系统高权 {{ raw.system_rights_count }} 单</template>）
            <input v-model="form.privilege_order_id" maxlength="120" placeholder="如 EXAMPLE-DB-0001" />
          </label>
        </div>
      </div>

      <div class="tracker-footer">
        <label class="checkbox-inline">
          <input v-model="form.rollback_ready" type="checkbox" />
          已确认回滚预案就绪
        </label>
        <div class="tracker-actions">
          <span v-if="okMsg" class="ok-msg">{{ okMsg }}</span>
          <span v-if="error" class="err-msg">{{ error }}</span>
          <button type="submit" class="button primary small" :disabled="saving">{{ saving ? '保存中…' : '保存变更进度' }}</button>
        </div>
      </div>
    </form>
    <div v-else-if="raw.next_shift_action || raw.not_started_reason" class="readonly-notes">
      <p v-if="raw.not_started_reason"><strong>未开始原因：</strong>{{ raw.not_started_reason }}</p>
      <p v-if="raw.next_shift_action"><strong>接班动作：</strong>{{ raw.next_shift_action }}</p>
    </div>
  </section>
</template>

<style scoped>
.change-tracker { margin: 14px 0; padding: 14px 16px; border: 1px solid #d6e2f0; border-radius: 10px; background: #fff; }
.tracker-head { display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 8px; margin-bottom: 10px; }
.tracker-title { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; }
.tracker-title strong { font-size: 13px; color: #243c5a; }
.pct-pill { font-size: 12px; font-weight: 700; color: #2a5ea8; background: #eaf2ff; padding: 2px 8px; border-radius: 999px; font-variant-numeric: tabular-nums; }
.stage-pill { font-size: 11px; font-weight: 600; padding: 2px 8px; border-radius: 5px; background: #edf2f8; color: #4a627d; }
.stage-pill.in_progress { background: #e8f2ff; color: #2563c2; }
.stage-pill.risk_blocked { background: #ffecef; color: #b72b42; }
.stage-pill.not_started { background: #fff4e0; color: #9a5f12; }
.stage-pill.finished { background: #e9f7ef; color: #1f764e; }
.risk-pill { font-size: 11px; font-weight: 600; padding: 2px 7px; border-radius: 4px; background: #ffe8ec; color: #b5243b; border: 1px solid #f4c1cb; }
.progress-bar-wrap { height: 7px; border-radius: 999px; background: #e7eef6; overflow: hidden; margin-bottom: 8px; }
.progress-bar-fill { height: 100%; border-radius: 999px; background: #3672c9; transition: width 0.25s ease; }
.progress-bar-fill.risk_blocked { background: #c93b52; }
.progress-bar-fill.finished { background: #26895d; }
.progress-bar-fill.not_started { background: #d4942a; }
.step-summary-line { margin: 0 0 12px; font-size: 12px; color: #364e6c; line-height: 1.6; }
.plan-window { color: #6e8099; }
.step-pipeline { margin: 10px 0 14px; padding: 10px 12px; background: #f7faff; border: 1px solid #e1ebf6; border-radius: 8px; }
.pipeline-head { display: flex; justify-content: space-between; align-items: center; margin-bottom: 8px; font-size: 12px; font-weight: 600; color: #3c5678; }
.step-list { list-style: none; margin: 0; padding: 0; display: grid; gap: 7px; }
.step-item { display: flex; align-items: flex-start; gap: 10px; padding: 6px 8px; border-radius: 6px; background: #fff; border: 1px solid #e5ecf4; }
.step-item.running { border-color: #9dc0f2; background: #f2f8ff; }
.step-item.failed { border-color: #f0b3be; background: #fff4f6; }
.step-item.done { opacity: 0.88; }
.step-dot { flex: none; width: 24px; height: 24px; border-radius: 50%; border: 1px solid #c3d2e4; background: #f3f7fc; color: #4c6482; font-size: 11px; font-weight: 700; display: grid; place-items: center; padding: 0; cursor: pointer; }
.step-item.done .step-dot { background: #258057; border-color: #258057; color: #fff; }
.step-item.running .step-dot { background: #2d68c4; border-color: #2d68c4; color: #fff; }
.step-item.failed .step-dot { background: #c53048; border-color: #c53048; color: #fff; }
.step-body { min-width: 0; flex: 1; }
.step-top { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; font-size: 12px; }
.step-name-input { font-size: 12px; padding: 3px 6px; min-width: 180px; }
.step-badge { font-size: 11px; padding: 1px 6px; border-radius: 4px; background: #edf2f8; color: #546982; }
.step-badge.done { background: #e8f7ef; color: #20764d; }
.step-badge.running { background: #e6f0ff; color: #2561be; }
.step-badge.failed { background: #ffe8ec; color: #b5243b; }
.step-mode { font-size: 10px; padding: 1px 5px; border-radius: 4px; background: #f0f4f8; color: #64778e; }
.step-meta { font-size: 11px; color: #6b7d95; margin-top: 3px; display: flex; flex-wrap: wrap; gap: 10px; }
.empty-steps-row { display: flex; align-items: center; justify-content: space-between; gap: 10px; margin-bottom: 12px; font-size: 12px; }
.correlated-box { margin: 10px 0 14px; padding: 10px 12px; border: 1px solid #f0c9cf; border-left: 4px solid #c53850; border-radius: 7px; background: #fff8f9; font-size: 12px; }
.correlated-box strong { color: #9c2238; display: block; margin-bottom: 6px; }
.correlated-box ul { margin: 0; padding: 0; list-style: none; display: grid; gap: 5px; }
.correlated-box li { display: flex; align-items: baseline; flex-wrap: wrap; gap: 6px; }
.inc-kind { font-size: 10px; padding: 1px 5px; border-radius: 4px; background: #ffe5e9; color: #a8263d; }
.inc-kind.event { background: #fff0db; color: #945912; }
.tracker-form { border-top: 1px dashed #dce6f2; padding-top: 12px; display: grid; gap: 12px; }
.field-title { display: block; font-size: 12px; font-weight: 600; color: #395373; margin-bottom: 6px; }
.stage-chips, .reason-chips { display: flex; flex-wrap: wrap; gap: 6px; }
.stage-chip, .reason-chip { border: 1px solid #d1ddec; background: #f7faff; color: #435c7b; border-radius: 6px; padding: 5px 10px; font-size: 12px; cursor: pointer; }
.stage-chip.active { background: #2d66be; border-color: #2d66be; color: #fff; font-weight: 600; }
.reason-chip.active { background: #fff1d9; border-color: #d99b38; color: #8c5308; font-weight: 600; }
.not-started-box { display: grid; gap: 6px; padding: 10px 12px; background: #fffcf5; border: 1px solid #eedcb9; border-radius: 8px; }
.not-started-box input, .tracker-grid input { width: 100%; box-sizing: border-box; font-size: 12px; padding: 7px 10px; border: 1px solid #cfdceb; border-radius: 6px; }
.tracker-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 10px; }
.tracker-grid label { display: grid; gap: 4px; font-size: 12px; color: #445e7e; font-weight: 500; }
.tracker-footer { display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 10px; }
.checkbox-inline { display: inline-flex; align-items: center; gap: 6px; font-size: 12px; color: #3e5776; cursor: pointer; }
.tracker-actions { display: flex; align-items: center; gap: 10px; }
.ok-msg { font-size: 12px; color: #1e7b51; }
.err-msg { font-size: 12px; color: #b92c43; }
.danger-link { color: #b92c43; }
.readonly-notes { font-size: 12px; color: #445d7b; background: #f6f9fd; padding: 10px 12px; border-radius: 6px; }
.readonly-notes p { margin: 3px 0; }
.impact-editor-box { display: grid; gap: 8px; padding: 10px 12px; background: #fffbf4; border: 1px solid #edd9b7; border-radius: 8px; }
.impact-checks { display: flex; flex-wrap: wrap; gap: 10px 16px; }
@media (max-width: 720px) { .tracker-grid { grid-template-columns: 1fr; } }
</style>
