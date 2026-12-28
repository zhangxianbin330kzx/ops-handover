<script setup>
import {computed, onMounted, reactive, ref} from 'vue';
import {request} from '../api.js';
import AppModal from './AppModal.vue';
import {timeText} from '../domain/handover.js';

const emit = defineEmits(['changed']);
const loading = ref(false), saving = ref(false), error = ref(''), info = ref('');
const showRestored = ref(false);
const data = ref({items: [], summary: {}});
const createOpen = ref(false), restoreTarget = ref(null), restoreBy = ref('值班员'), restoreNote = ref('');
const form = reactive({
  kind: 'silence', system_code: '', target: '', category: '变更静默',
  summary: '', reason: '', impact: '', related_order_id: '', operator: '值班员', expected_restore_at: '',
});

const visibleItems = computed(() => (data.value.items || []).filter(item =>
  item.kind === 'silence' && (showRestored.value || item.status === 'active')
));

async function load() {
  loading.value = true; error.value = '';
  try { data.value = await request('/controls'); }
  catch (err) { error.value = err.message; }
  finally { loading.value = false; }
}

function openCreate() {
  Object.assign(form, {
    kind: 'silence', system_code: '', target: '',
    category: '变更静默',
    summary: '', reason: '', impact: '', related_order_id: '', operator: '值班员', expected_restore_at: '',
  });
  createOpen.value = true;
}

async function submitCreate() {
  saving.value = true; error.value = ''; info.value = '';
  try {
    const payload = {...form, kind: 'silence', expected_restore_at: form.expected_restore_at.replace('T', ' ')};
    await request('/controls', {method: 'POST', body: payload});
    createOpen.value = false;
    info.value = '已登记告警屏蔽规则。';
    await load();
    emit('changed');
  } catch (err) { error.value = err.message; }
  finally { saving.value = false; }
}

async function confirmRestore() {
  if (!restoreTarget.value) return;
  saving.value = true; error.value = '';
  try {
    await request('/controls/' + encodeURIComponent(restoreTarget.value.id) + '/restore', {
      method: 'POST', body: {restored_by: restoreBy.value || '值班员', restore_note: restoreNote.value.trim()},
    });
    restoreTarget.value = null; restoreNote.value = '';
    info.value = '已标记解除告警屏蔽并写入审计流水。';
    await load();
    emit('changed');
  } catch (err) { error.value = err.message; }
  finally { saving.value = false; }
}

onMounted(load);
</script>

<template>
  <section class="panel controls-view" aria-labelledby="controls-title">
    <header class="controls-header">
      <div>
        <h2 id="controls-title">告警屏蔽台账</h2>
        <p class="muted">核实预计恢复时间。监控恢复后，请在对应记录上确认解除。</p>
      </div>
      <div class="controls-actions">
        <button type="button" class="button primary small" @click="openCreate">＋ 登记告警屏蔽</button>
        <button type="button" class="button ghost small" :disabled="loading" @click="load">刷新</button>
      </div>
    </header>

    <div class="controls-summary">
      <div class="ctrl-stat active" :class="{warn: data.summary?.overdue_silences}">
        <span>生效中告警屏蔽</span><strong>{{ data.summary?.active_silences || 0 }}</strong>
        <small v-if="data.summary?.overdue_silences" class="overdue-pill">超期 {{ data.summary.overdue_silences }}</small>
      </div>
      <label class="show-restored-toggle"><input v-model="showRestored" type="checkbox"> 显示已解除记录</label>
    </div>

    <p v-if="error" class="error-message" role="alert">{{ error }}</p>
    <p v-else-if="info" class="success-message" role="status">{{ info }}</p>

    <div class="controls-grid">
      <article v-for="item in visibleItems" :key="item.id" class="control-card" :class="[item.health_state]">
        <header>
          <div class="ctrl-badges">
            <span class="kind-badge silence">告警屏蔽</span>
            <span class="sys-badge">{{ item.system_code }}</span>
            <span v-if="item.category" class="cat-badge">{{ item.category }}</span>
            <span v-if="item.is_overdue" class="state-badge overdue">超期未解除</span>
            <span v-else-if="item.is_expiring_soon" class="state-badge expiring">即将到期</span>
            <span v-else-if="item.status==='restored'" class="state-badge restored">已解除恢复</span>
            <span v-else class="state-badge active">生效中</span>
          </div>
          <button v-if="item.status==='active'" type="button" class="button small ghost" @click="restoreTarget=item;restoreNote=''">确认已解除</button>
        </header>
        <h3>{{ item.summary }}</h3>
        <p v-if="item.target" class="ctrl-line"><strong>涉及告警/对象：</strong>{{ item.target }}</p>
        <p v-if="item.reason" class="ctrl-line"><strong>屏蔽原因：</strong>{{ item.reason }}</p>
        <p v-if="item.impact" class="ctrl-line"><strong>影响范围：</strong>{{ item.impact }}</p>
        <footer>
          <span>操作人：{{ item.operator }}</span>
          <span>生效时间：{{ item.started_at }}</span>
          <span :class="{'overdue-text':item.is_overdue}">预计解除：{{ item.expected_restore_at || '未设置（需关注）' }}</span>
          <span v-if="item.related_order_id">关联变更：<code>{{ item.related_order_id }}</code></span>
          <span v-if="item.restored_at">解除记录：{{ item.restored_by }} 于 {{ timeText(item.restored_at) }} {{ item.restore_note }}</span>
        </footer>
      </article>
      <p v-if="!visibleItems.length" class="empty-state">{{ loading ? '正在加载…' : '当前无生效中的告警屏蔽规则。' }}</p>
    </div>
  </section>

  <AppModal v-if="createOpen" title="登记告警屏蔽 / 静默规则" wide @close="createOpen=false">
    <form class="ctrl-form" @submit.prevent="submitCreate">
      <div class="form-grid">
        <label>所属系统 *<input v-model="form.system_code" required placeholder="如 PAY / ACT / AUTH / DASP / DPS / LMP / CIMS / BPC / DSI"></label>
        <label>涉及告警规则/指标<input v-model="form.target" placeholder="如 告警规则名 / 指标 / 节点"></label>
        <label>静默类别
          <select v-model="form.category"><option>变更静默</option><option>维护静默</option><option>故障收敛屏蔽</option><option>其他静默</option></select>
        </label>
        <label>预计解除时间<input v-model="form.expected_restore_at" type="datetime-local"></label>
        <label class="full">屏蔽内容摘要 *<input v-model="form.summary" required placeholder="简明说明屏蔽的告警项与范围"></label>
        <label class="full">原因说明<textarea v-model="form.reason" rows="2"></textarea></label>
        <label>影响范围<input v-model="form.impact" placeholder="对监控覆盖的影响"></label>
        <label>关联变更单号<input v-model="form.related_order_id" placeholder="选填，如 EXAMPLE-CHANGE-001"></label>
        <label>操作人<input v-model="form.operator" required></label>
      </div>
      <div class="form-actions">
        <button type="button" class="button ghost" @click="createOpen=false">取消</button>
        <button type="submit" class="button primary" :disabled="saving">{{ saving?'保存中…':'保存登记' }}</button>
      </div>
    </form>
  </AppModal>

  <AppModal v-if="restoreTarget" title="确认解除告警屏蔽" @close="restoreTarget=null">
    <p><strong>{{ restoreTarget.system_code }}</strong> · {{ restoreTarget.summary }}</p>
    <form class="ctrl-form" @submit.prevent="confirmRestore">
      <label>核实/操作人<input v-model="restoreBy" required></label>
      <label>解除验证说明<textarea v-model="restoreNote" rows="3" placeholder="说明已解除告警静默规则，并确认监控采集正常"></textarea></label>
      <div class="form-actions">
        <button type="button" class="button ghost" @click="restoreTarget=null">取消</button>
        <button type="submit" class="button primary" :disabled="saving">确认已解除</button>
      </div>
    </form>
  </AppModal>
</template>

<style scoped>
.controls-header{display:flex;justify-content:space-between;align-items:flex-start;gap:12px;flex-wrap:wrap;margin-bottom:14px}
.controls-header h2{margin:0;font-size:18px;color:#1d3557}.controls-header p{margin:5px 0 0;font-size:12px}
.controls-actions{display:flex;gap:8px;flex-wrap:wrap}
.controls-summary{display:flex;align-items:center;gap:10px;flex-wrap:wrap;margin-bottom:14px}
.ctrl-stat{display:inline-flex;align-items:center;gap:8px;padding:7px 13px;border:1px solid #d7e2f0;border-radius:8px;background:#f7fafe;color:#415b7c;font-size:12px}
.ctrl-stat strong{font-size:17px;color:#1e4174}.ctrl-stat.active{border-color:#93b6e6}
.ctrl-stat.warn{border-color:#efc2ca;background:#fff6f7}
.overdue-pill{padding:1px 6px;border-radius:4px;background:#c42d42;color:#fff;font-size:10px;font-weight:600}
.show-restored-toggle{margin-left:auto;display:inline-flex;align-items:center;gap:6px;font-size:12px;color:#5f728c}
.controls-grid{display:grid;gap:10px}
.control-card{padding:13px 15px;border:1px solid #dce5f0;border-left:4px solid #3b74c9;border-radius:9px;background:#fff}
.control-card.overdue{border-left-color:#c42d42;background:#fff9fa}
.control-card.expiring{border-left-color:#cc7f16;background:#fffcf4}
.control-card.restored{border-left-color:#68a384;background:#f8fbf9;opacity:.78}
.control-card header{display:flex;justify-content:space-between;align-items:center;gap:10px;flex-wrap:wrap;margin-bottom:8px}
.ctrl-badges{display:flex;align-items:center;gap:6px;flex-wrap:wrap}
.kind-badge{padding:2px 7px;border-radius:4px;font-size:11px;font-weight:600}
.kind-badge.silence{background:#fff2db;color:#985c0f}
.sys-badge{padding:2px 7px;border-radius:4px;background:#eef2f8;color:#2c486d;font-weight:600;font-size:11px}
.cat-badge{font-size:11px;color:#687b94}
.state-badge{padding:2px 7px;border-radius:4px;font-size:11px;font-weight:600}
.state-badge.overdue{background:#ffe6ea;color:#b8253a}.state-badge.expiring{background:#fff1d6;color:#995c0d}
.state-badge.active{background:#e7f2ff;color:#2357b3}.state-badge.restored{background:#e9f7ef;color:#21714a}
.control-card h3{margin:0 0 6px;font-size:14px;color:#203959}
.ctrl-line{margin:3px 0;font-size:12px;color:#4f647f}.ctrl-line strong{color:#6f829a;font-weight:500}
.control-card footer{display:flex;gap:14px;flex-wrap:wrap;margin-top:8px;padding-top:8px;border-top:1px solid #edf1f7;font-size:11px;color:#6f829a}
.overdue-text{color:#b8253a;font-weight:600}
.ctrl-form label{display:flex;flex-direction:column;gap:4px;font-size:12px;color:#4a607a;margin-bottom:8px}
.ctrl-form input,.ctrl-form select,.ctrl-form textarea{padding:7px 9px;border:1px solid #cbd7e6;border-radius:6px;font-size:12.5px}
</style>
