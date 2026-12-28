import {computed, ref, watch} from 'vue';
import {infoTitles, orderedReviewKeys} from '../domain/handover-info.js';
import D from '../domain/ops-data.js';
import {shiftOf, titles} from '../domain/handover.js';

export function useModuleReview(recordRef, {busy, readOnly, dirty}) {
  const activeKey = ref('final'), notice = ref('');
  const modules = computed(() => {
    const record = recordRef.value;
    if (!record) return [];
    const keys = orderedReviewKeys(D.keysForShift(shiftOf(record), record), record.summary?.groups);
    return keys.map(key => {
      const group = record.summary?.groups[key];
      const total = group?.total ?? 0, checked = group?.checked ?? 0;
      return {key, title:titles[key], total, checked,
        complete:(group?.request_status === 'ok' || group?.collection_gap || key === 'batch' || key in infoTitles) && total > 0 && checked === total};
    });
  });
  const activeModule = computed(() => modules.value.find(module => module.key === activeKey.value) || null);
  const completedCount = computed(() => modules.value.filter(module => module.complete).length);
  const allComplete = computed(() => modules.value.length > 0 && completedCount.value === modules.value.length);
  const completion = () => Object.fromEntries(modules.value.map(module => [module.key, module.complete]));
  let identity, previousCompletion = {}, pendingCompletion = null;

  function initialKey() {
    if (readOnly.value) return modules.value[0]?.key || 'final';
    return modules.value.find(module => !module.complete)?.key || 'final';
  }

  function nextIncomplete(key) {
    const values = modules.value, index = values.findIndex(module => module.key === key);
    for (let offset = 1; offset <= values.length; offset++) {
      const module = values[(index + offset) % values.length];
      if (!module.complete) return module.key;
    }
    return 'final';
  }

  function select(key) {
    if (dirty.value) { notice.value = '有未保存批注，请先保存或丢弃草稿后切换模块。'; return false; }
    if (busy.value) { notice.value = '正在保存核对结果，请稍候再切换模块。'; return false; }
    if (key !== 'final' && !modules.value.some(module => module.key === key)) return false;
    pendingCompletion = null;
    // 手动选择建立新的观察基线，回看已完成模块不应被延迟的 watch 再次跳走。
    previousCompletion = completion();
    activeKey.value = key;
    notice.value = '';
    return true;
  }

  function continueReview() {
    const current = activeModule.value;
    return select(current && !current.complete ? current.key : nextIncomplete(activeKey.value));
  }

  watch(() => ({
    identity:recordRef.value ? [recordRef.value.id, recordRef.value.revision, recordRef.value.round, recordRef.value.handover].join('|') : '',
    readOnly:readOnly.value, phase:recordRef.value?.phase,
    busy:busy.value, dirty:dirty.value, complete:completion(),
  }), (state, previous) => {
    if (identity !== state.identity || previous?.readOnly !== state.readOnly) {
      identity = state.identity;
      pendingCompletion = null;
      previousCompletion = state.complete;
      // 草稿保存在明细工作区中；版本变化时即使全部完成，也不能先进入汇总将其卸载。
      activeKey.value = state.dirty
        ? (modules.value.some(module => module.key === activeKey.value) ? activeKey.value : modules.value[0]?.key || 'final')
        : initialKey();
      notice.value = '';
      return;
    }
    const current = activeModule.value;
    if (state.readOnly || state.phase !== 'PENDING_CONFIRM') pendingCompletion = null;
    else {
      if (!current?.complete) pendingCompletion = null;
      if (current?.complete && previousCompletion[current.key] === false) pendingCompletion = current;
      if (pendingCompletion?.key === activeKey.value && current?.complete && !state.busy && !state.dirty) {
        const completedTitle = pendingCompletion.title;
        activeKey.value = nextIncomplete(current.key);
        const next = activeModule.value;
        notice.value = completedTitle + '已核对完成，' + (next ? '接下来核对' + next.title + '。' : '全部模块已完成，请进行最终确认。');
        pendingCompletion = null;
      }
    }
    previousCompletion = state.complete;
  }, {immediate:true, flush:'post'});

  return {modules, activeKey, activeModule, completedCount, allComplete, notice, select, continueReview};
}
