import {computed, onScopeDispose, ref, watch} from 'vue';
import {diagnosticMessage, request} from '../api.js';

export function assistantRecordKey(record) {
  return record ? JSON.stringify([record.id, record.revision, record.version]) : '';
}

export function assistantContextMatches(context, record) {
  return !!context && !!record && context.record_id === record.id &&
    context.revision === record.revision && context.version === record.version;
}

export function assistantHistory(messages) {
  const result = [];
  let length = 0;
  for (let index = messages.length - 2; index >= 0 && result.length < 12; index -= 2) {
    const pair = messages.slice(index, index + 2).map(({role, content}) => ({role, content}));
    const size = pair.reduce((total, item) => total + [...item.content].length, 0);
    if (length + size > 32000) break;
    result.unshift(...pair); length += size;
  }
  return result;
}

export function useAiAssistant(record, sendRequest = request) {
  const status = ref(null), checking = ref(false), statusError = ref('');
  const draft = ref(''), messages = ref([]), pendingQuestion = ref('');
  const busy = ref(false), error = ref(''), notice = ref(''), stale = ref(false);
  let sequence = 0, disposed = false;
  const configured = computed(() => status.value?.configured === true);
  const canSend = computed(() => configured.value && !!record.value && !checking.value && !busy.value && !stale.value &&
    draft.value.trim().length > 0 && [...draft.value.trim()].length <= 2000);

  watch(() => assistantRecordKey(record.value), (next, previous) => {
    sequence += 1;
    const hadConversation = !!(messages.value.length || pendingQuestion.value || draft.value || stale.value);
    messages.value = []; pendingQuestion.value = ''; draft.value = '';
    busy.value = false; error.value = ''; stale.value = false;
    notice.value = previous && next !== previous && hadConversation
      ? (next ? '交接记录或状态已更新，已清空旧会话。请基于当前版本重新提问。' : '已离开交接记录，会话已清空。') : '';
  }, {flush:'sync'});

  onScopeDispose(() => { disposed = true; sequence += 1; });

  async function loadStatus() {
    if (checking.value || disposed) return;
    checking.value = true; statusError.value = '';
    try {
      const result = await sendRequest('/assistant/status');
      if (disposed) return;
      if (typeof result?.configured !== 'boolean' || typeof result.message !== 'string') throw new Error('助手状态返回无效，请重新检测。');
      status.value = result;
    } catch (failure) {
      if (!disposed) { status.value = null; statusError.value = failure.message || '无法读取助手状态，请重试。'; }
    } finally { if (!disposed) checking.value = false; }
  }

  async function send() {
    if (!canSend.value || disposed) return false;
    const current = record.value, key = assistantRecordKey(current), requestSequence = ++sequence;
    const question = draft.value.trim();
    const history = assistantHistory(messages.value);
    busy.value = true; error.value = ''; notice.value = ''; pendingQuestion.value = question;
    const active = () => !disposed && requestSequence === sequence && key === assistantRecordKey(record.value);
    try {
      const result = await sendRequest('/handovers/' + encodeURIComponent(current.id) + '/assistant', {
        method:'POST', body:{expected_version:current.version, revision:current.revision, question, history}, timeout:95000,
      });
      if (!active()) return false;
      if (!assistantContextMatches(result?.context, current)) {
        stale.value = true;
        throw new Error('回答对应的交接版本已过期，请刷新交接页面后再提问。');
      }
      if (typeof result.answer !== 'string' || !result.answer.trim() || !Array.isArray(result.evidence) ||
        result.evidence.some(item => !item || ['id','title','module'].some(field => typeof item[field] !== 'string'))) {
        throw new Error('助手返回的回答格式无效，请重试。');
      }
      const queries = result.queries === undefined ? [] : result.queries;
      if (!Array.isArray(queries) || queries.length > 4 || queries.some(item => !item ||
        ['module','label','queried_at'].some(field => typeof item[field] !== 'string' || !item[field].trim()) ||
        !['ok','unconfigured','no_data','error','unavailable_scope'].includes(item.status) ||
        !['sample','upstream'].includes(item.source) || typeof item.truncated !== 'boolean' ||
        !item.scope || typeof item.scope.handover_date !== 'string' || !item.scope.handover_date.trim() ||
        !['morning','evening'].includes(item.scope.handover))) {
        throw new Error('助手返回的查询记录格式无效，请重试。');
      }
      messages.value.push({role:'user', content:question}, {role:'assistant', content:result.answer,
        evidence:result.evidence, context:result.context, queries:queries.map(item => ({
          module:item.module, label:item.label, status:item.status, source:item.source, queried_at:item.queried_at,
          scope:{handover_date:item.scope.handover_date, handover:item.scope.handover}, truncated:item.truncated,
        }))});
      draft.value = '';
      return true;
    } catch (failure) {
      if (!active()) return false;
      if (['STALE_VERSION','STALE_REVISION'].includes(failure.code)) {
        stale.value = true;
        error.value = '交接记录已更新，请刷新交接页面后再提问。';
      } else if (failure.code === 'ASSISTANT_UNCONFIGURED') {
        status.value = {configured:false, mode:'adapter', message:'内网模型尚未接入，请完成配置后重新检测。'};
        error.value = '内网模型尚未接入，问题已保留。';
      } else if (failure.code === 'TIMEOUT') error.value = '浏览器等待助手响应超时，尚未收到后端结果，问题已保留。';
      else if (failure.code === 'ASSISTANT_TIMEOUT') error.value = '本次分析总时间超限（包含模型与业务查询），问题已保留。';
      else error.value = failure.message || '助手暂时无法回答，问题已保留，请重试。';
      error.value = diagnosticMessage(failure, error.value);
      return false;
    } finally {
      if (active()) { busy.value = false; pendingQuestion.value = ''; }
    }
  }

  return {status, checking, statusError, configured, draft, messages, pendingQuestion, busy, error, notice, stale,
    canSend, loadStatus, send};
}
