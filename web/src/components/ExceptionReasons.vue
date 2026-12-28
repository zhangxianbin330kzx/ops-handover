<script setup>
import {computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch} from 'vue';
import {reasonError, reasonTemplates} from '../domain/reason-validation.js';

const props = defineProps({
  record:{type:Object, required:true}, group:String, itemId:String, inline:Boolean, startEdit:Boolean,
  busy:Boolean, editable:Boolean, expanded:Boolean, saveReasons:Function, draftReason:Function,
});
const emit = defineEmits(['dirty']);
function batchContext(item){
  const rows=props.record.snapshot?.supplemental?.batch?.data;
  if(!props.startEdit || item.group!=='batch' || !Array.isArray(rows))return '';
  const row=rows.find(r=>r.system===item.system && r.region===item.region);
  return row?.abnormal_detail || '该分组未返回异常明细，请核实批次状态。';
}
const editing = ref(null), draft = ref(''), saving = ref(false), error = ref('');
const draftingId = ref('');
const batchMode = ref(false);
const batchDrafts = reactive({});
const groupLabels = {inspection:'巡检',alerts:'告警',batch:'批次'};
const items = computed(() => (props.record.exception_items || []).filter(item => !props.group || item.group === props.group)
  .filter(item => props.itemId === undefined || item.id === props.itemId));
const inheritedSet = computed(() => new Set(props.record.inherited_reason_ids || []));
const missing = computed(() => items.value.filter(item => !item.reason?.trim() ||
  (props.editable && ['DRAFT','REJECTED'].includes(props.record.phase) && reasonError(item.reason))));
const countText = computed(() => `已说明 ${items.value.length - missing.value.length} / ${items.value.length} 项`);
const batchChanges = computed(() => {
  const out = {};
  for (const item of items.value) {
    if (item.id in batchDrafts) {
      const val = String(batchDrafts[item.id] ?? '').trim();
      if (val !== (item.reason || '').trim()) out[item.id] = val;
    }
  }
  return out;
});
const batchErrors = computed(() => {
  const errs = {};
  for (const [id, val] of Object.entries(batchChanges.value)) {
    if (val) {
      const e = reasonError(val);
      if (e) errs[id] = e;
      else if ([...val].length > 2000) errs[id] = '最多 2000 字符';
    }
  }
  return errs;
});
const dirty = computed(() => (!!editing.value && draft.value !== editing.value.reason) || (batchMode.value && Object.keys(batchChanges.value).length > 0));
const stale = computed(() => {
  const edit = editing.value;
  if (!edit) return false;
  const current = items.value.find(item => item.id === edit.id);
  return props.record.id !== edit.recordId || props.record.revision !== edit.revision ||
    !current || (current.reason || '') !== edit.reason;
});
const rows = computed(() => {
  const pending = new Set(missing.value.map(item => item.id));
  const sorted = [...missing.value,...items.value.filter(item => !pending.has(item.id))];
  // A conflicting refresh can remove the item. Keep its editor available to copy or discard the draft.
  if (editing.value && !sorted.some(item => item.id === editing.value.id)) sorted.unshift(editing.value);
  return sorted;
});
const length = computed(() => [...draft.value].length);
const locked = computed(() => props.busy || saving.value);
const validationError = computed(() => reasonError(draft.value));
const template = computed(() => reasonTemplates[editing.value?.group] || '');
const canInsertTemplate = computed(() => !!editing.value && !!template.value && !draft.value.trim() &&
  !locked.value && props.editable && !stale.value);
const canSave = computed(() => editing.value && !locked.value && props.editable && !stale.value &&
  draft.value.trim() !== editing.value.reason && length.value <= 2000 && !validationError.value);
const canBatchSave = computed(() => batchMode.value && !locked.value && props.editable &&
  Object.keys(batchChanges.value).length > 0 && Object.keys(batchErrors.value).length === 0);
let input;

function storageKey(itemId) { return `ops:reason-draft:${props.record.id}:${itemId}`; }
function readSavedDraft(itemId) {
  try { return sessionStorage.getItem(storageKey(itemId)); } catch { return null; }
}
function writeSavedDraft(itemId, value) {
  try {
    if (value) sessionStorage.setItem(storageKey(itemId), value);
    else sessionStorage.removeItem(storageKey(itemId));
  } catch {}
}

function begin(item, focus = true) {
  if (locked.value || dirty.value || !props.editable) return;
  batchMode.value = false;
  editing.value = {id:item.id,group:item.group,title:item.title,reason:item.reason || '',recordId:props.record.id,revision:props.record.revision};
  const restored = !item.reason ? readSavedDraft(item.id) : null;
  draft.value = restored || editing.value.reason;
  error.value = '';
  if (focus) nextTick(() => input?.focus());
}

function close() {
  if (editing.value) writeSavedDraft(editing.value.id, '');
  editing.value = null;
  draft.value = ''; error.value = '';
}

function enterBatch() {
  if (locked.value || !props.editable) return;
  close();
  Object.keys(batchDrafts).forEach(k => delete batchDrafts[k]);
  for (const item of rows.value) {
    batchDrafts[item.id] = item.reason || readSavedDraft(item.id) || '';
  }
  batchMode.value = true;
  error.value = '';
}

function exitBatch() {
  batchMode.value = false;
  Object.keys(batchDrafts).forEach(k => delete batchDrafts[k]);
  error.value = '';
}

function insertTemplate() {
  if (!canInsertTemplate.value) return;
  draft.value = template.value;
  error.value = '';
  nextTick(() => input?.focus());
}

async function aiDraft(itemId, targetBatch = false) {
  if (locked.value || draftingId.value || !props.draftReason) return;
  draftingId.value = itemId;
  error.value = '';
  try {
    const res = await props.draftReason(itemId);
    if (res?.draft) {
      if (targetBatch) batchDrafts[itemId] = res.draft;
      else draft.value = res.draft;
    }
  } catch (err) {
    error.value = err.message || 'AI 辅助起草失败';
  } finally {
    draftingId.value = '';
  }
}

async function save() {
  if (!canSave.value) return;
  saving.value = true; error.value = '';
  try {
    if (await props.saveReasons({[editing.value.id]:draft.value.trim()})) {
      writeSavedDraft(editing.value.id, '');
      close();
    } else error.value = '原因未保存，输入内容已保留。';
  } catch (failure) {
    error.value = (failure.message ? failure.message + ' ' : '') + '原因未保存，输入内容已保留。';
  } finally { saving.value = false; }
}

async function saveBatch() {
  if (!canBatchSave.value) return;
  saving.value = true; error.value = '';
  try {
    const changes = {...batchChanges.value};
    if (await props.saveReasons(changes)) {
      for (const id of Object.keys(changes)) writeSavedDraft(id, '');
      exitBatch();
    } else error.value = '批量保存失败，输入内容已保留。';
  } catch (failure) {
    error.value = (failure.message ? failure.message + ' ' : '') + '批量保存失败，输入内容已保留。';
  } finally { saving.value = false; }
}

watch(dirty, value => emit('dirty',value), {immediate:true,flush:'sync'});
watch(draft, val => {
  error.value = '';
  if (editing.value && val !== editing.value.reason) writeSavedDraft(editing.value.id, val);
});
onMounted(() => {
  if (props.inline && props.editable && items.value.length === 1) begin(items.value[0],false);
  else if(props.startEdit && props.editable && missing.value.length){
    if(missing.value.length>1) enterBatch();
    else begin(missing.value[0]);
  }
});
onBeforeUnmount(() => emit('dirty',false));
</script>

<template>
  <component :is="inline || group ? 'section' : 'details'" v-if="rows.length" class="exception-reasons" :class="{'inline-reason':inline}" :open="!inline && !group && expanded ? true : undefined" :aria-label="inline ? '批次异常原因' : group ? '本模块异常原因' : '异常原因记录'">
    <summary v-if="!inline && !group">异常原因 · {{ countText }}</summary>
    <header v-else-if="!inline" class="section-heading">
      <h3>异常原因</h3>
      <div class="reason-header-tools">
        <span class="badge" :class="missing.length?'unknown':'ok'">{{ editable && record.exception_gate_active!==false ? (missing.length ? `${missing.length} 项待填或补充` : '已填齐') : countText }}</span>
        <button v-if="editable && rows.length > 1 && !batchMode" type="button" class="button ghost small" :disabled="locked || dirty" @click="enterBatch">批量填写全部（{{ rows.length }}）</button>
      </div>
    </header>

    <!-- Batch edit mode (D1) -->
    <form v-if="batchMode && editable" class="batch-reason-form" @submit.prevent="saveBatch">
      <div v-for="item in rows" :key="'b-'+item.id" class="batch-item">
        <div class="batch-item-head">
          <strong><span v-if="!group" class="muted">{{ groupLabels[item.group] }} · </span>{{ item.title }}</strong>
          <span v-if="inheritedSet.has(item.id)" class="inherited-badge">沿用自上一版本 · 请核实</span>
          <button v-if="draftReason" type="button" class="ai-draft-btn" :disabled="locked || !!draftingId" @click="aiDraft(item.id, true)">{{ draftingId===item.id ? '生成中…' : '✨ AI 起草' }}</button>
        </div>
        <p v-if="batchContext(item)" class="ops-context">{{batchContext(item)}}</p>
        <textarea :aria-label="item.title+'异常原因'" v-model="batchDrafts[item.id]" rows="2" :disabled="locked" placeholder="填写具体原因、检查对象、处理动作或当前结果" />
        <p v-if="batchErrors[item.id]" class="error-message">{{ batchErrors[item.id] }}</p>
      </div>
      <p v-if="error" class="error-message" role="alert">{{ error }}</p>
      <div class="reason-actions">
        <span class="muted">已修改 {{ Object.keys(batchChanges).length }} 项</span>
        <button type="button" class="button ghost small" :disabled="locked" @click="exitBatch">取消批量编辑</button>
        <button type="submit" class="button primary small" :disabled="!canBatchSave">{{ saving ? '批量保存中…' : '一次保存全部修改' }}</button>
      </div>
    </form>

    <ul v-else>
      <li v-for="item in rows" :key="item.id">
        <div v-if="!inline || editing?.id !== item.id" class="reason-heading">
          <div class="reason-title-wrap">
            <strong v-if="inline">批次异常原因</strong>
            <strong v-else><span v-if="!group" class="muted">{{ groupLabels[item.group] }} · </span>{{ item.title }}</strong>
            <span v-if="inheritedSet.has(item.id)" class="inherited-badge">沿用自上一版本 · 请核实</span>
          </div>
          <button v-if="editable && editing?.id !== item.id" type="button" :class="item.reason ? 'text-button' : 'button primary small'" :disabled="locked || dirty" @click="begin(item)">{{ item.reason ? '修改' : '填写' }}</button>
        </div>
        <form v-if="editing?.id === item.id" @submit.prevent="save">
          <div class="edit-label-row">
            <label>{{ inline ? '批次异常原因' : '异常原因' }}</label>
            <button v-if="draftReason" type="button" class="ai-draft-btn" :disabled="locked || !!draftingId || stale || !editable" @click="aiDraft(editing.id, false)">{{ draftingId===editing.id ? '✨ 正在起草…' : '✨ AI 辅助起草' }}</button>
          </div>
          <p v-if="batchContext(item)" class="ops-context">{{batchContext(item)}}</p>
          <textarea :aria-label="item.title+'异常原因'" :ref="element => { input = element }" v-model="draft" :rows="inline ? 3 : 4" :disabled="locked" :readonly="stale || !editable" :placeholder="inline ? '填写各类异常的原因及处理进展。' : '填写具体原因、检查对象、处理动作或当前结果。根因未查明时，可如实写排查进展。'" />
          <details v-if="template" class="reason-template"><summary>{{ groupLabels[editing.group] }}填写模板</summary><pre>{{ template }}</pre><button type="button" class="button ghost small" :disabled="!canInsertTemplate" @click="insertTemplate">填入模板</button><span v-if="draft.trim()" class="hint">已有输入，不会覆盖；需填入模板时请先手动清空。</span></details>
          <p v-if="stale" class="hint" role="alert">记录已更新，当前草稿不能覆盖新版本。可先复制文字，再放弃修改并查看最新原因。</p>
          <p v-else-if="!editable && !locked" class="hint">当前记录只读，可复制文字后放弃修改。</p>
          <p v-else-if="length > 2000" class="error-message" role="alert">原因最多 2000 个字符，当前 {{ length }} 个。</p>
          <p v-else-if="validationError" class="error-message" role="alert">{{ validationError }}</p>
          <p v-else-if="editing.reason && !draft.trim()" class="hint">清空后保存，此项将重新变为待填。</p>
          <p v-if="error" class="error-message" role="alert">{{ error }}</p>
          <div class="reason-actions"><span class="muted" role="status">{{ dirty ? '尚未保存（草稿已本地暂存）' : '' }}</span><button type="button" class="button ghost small" :disabled="locked" @click="close">{{ dirty ? '放弃修改' : '取消' }}</button><button type="submit" class="button primary small" :disabled="!canSave">{{ saving ? '保存中…' : '保存原因' }}</button></div>
        </form>
        <p v-else class="saved-reason" :class="{'muted':!item.reason}">{{ item.reason || (editable ? '未填写原因' : '未记录原因') }}</p>
      </li>
    </ul>
  </component>
</template>

<style scoped>
.exception-reasons { margin-bottom:18px; padding:14px 16px; border:1px solid #e1e7ef; border-radius:12px; }
.exception-reasons.inline-reason { margin:0; padding:0; border:0; border-radius:0; }
.exception-reasons.inline-reason li { padding:0; }
.exception-reasons.inline-reason form { margin-top:0; }
.exception-reasons summary { cursor:pointer; font-weight:600; }
.exception-reasons .section-heading { margin:0 0 10px; }
.reason-header-tools { display:flex; align-items:center; gap:8px; flex-wrap:wrap; }
.exception-reasons h3,.exception-reasons p { margin:0; }
.exception-reasons ul { list-style:none; margin:0; padding:0; }
.exception-reasons li { padding:10px 0; }
.exception-reasons li+li { border-top:1px solid #e5eaf0; }
.exception-reasons li:last-child { padding-bottom:0; }
.reason-heading,.reason-actions { display:flex; align-items:center; gap:8px; }
.reason-heading { justify-content:space-between; }
.reason-title-wrap { display:flex; align-items:center; flex-wrap:wrap; gap:6px; min-width:0; }
.reason-heading strong,.saved-reason { min-width:0; overflow-wrap:anywhere; }
.reason-heading button { flex:none; }
.inherited-badge { font-size:11px; padding:1px 7px; border-radius:999px; background:#fff4df; color:#965b10; border:1px solid #ebd19d; white-space:nowrap; }
.edit-label-row { display:flex; align-items:center; justify-content:space-between; gap:8px; margin-bottom:4px; font-size:12px; font-weight:600; color:#3d5676; }
.ai-draft-btn { border:1px solid #bfd5f2; background:#f0f6ff; color:#245bb4; border-radius:6px; padding:2px 9px; font-size:11.5px; cursor:pointer; white-space:nowrap; }
.ai-draft-btn:hover:not(:disabled) { background:#e2eeff; }
.batch-reason-form { display:grid; gap:10px; }
.batch-item { padding:10px; border:1px solid #e2eaf3; border-radius:8px; background:#fafcff; display:grid; gap:6px; }
.batch-item-head { display:flex; align-items:center; justify-content:space-between; flex-wrap:wrap; gap:6px; font-size:12.5px; }
.exception-reasons .saved-reason { margin-top:4px; white-space:pre-wrap; }
.exception-reasons form,.exception-reasons form p { margin-top:8px; }
.exception-reasons textarea { display:block; margin:4px 0; width:100%; max-width:100%; box-sizing:border-box; }
.reason-template { margin-top:8px; }
.reason-template pre { white-space:pre-wrap; overflow-wrap:anywhere; font:inherit; color:#52657a; }
.reason-template .hint { margin-left:8px; }
.reason-actions { justify-content:flex-end; flex-wrap:wrap; margin-top:8px; }
.reason-actions .muted { margin-right:auto; }
</style>
