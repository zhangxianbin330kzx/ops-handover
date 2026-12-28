import {computed, ref, shallowRef, watch} from 'vue';

export function useNoticeDraft(recordRef, {busy, readOnly}) {
  const draft = ref(''), baseline = shallowRef(null), pendingRestore = shallowRef(null);
  let synchronizing = false;
  const current = () => ({
    id:recordRef.value.id, version:recordRef.value.version,
    context:recordRef.value.notice_context, content:recordRef.value.notice,
    customized:recordRef.value.notice_customized,
  });
  const sameScope = (left, right) => left.id === right.id && left.context === right.context;
  const dirty = computed(() => !!baseline.value && draft.value !== baseline.value.content);
  const stale = computed(() => {
    if (!dirty.value) return false;
    const latest = current(), original = baseline.value;
    return !sameScope(latest, original) || latest.version !== original.version || latest.content !== original.content;
  });
  const length = computed(() => [...draft.value].length);
  const validation = computed(() => !draft.value.trim() ? '消息正文不能为空或仅包含空白。'
    : length.value > 100000 ? '消息正文最多 100000 个字符。' : '');
  const lockReason = computed(() => readOnly.value ? '历史消息只读，可以选择并复制正文。'
    : !recordRef.value.notice_editable ? recordRef.value.notice_lock_reason || '当前消息已锁定，可以选择并复制正文。' : '');
  const editable = computed(() => !busy.value && !lockReason.value && !stale.value);
  const canSave = computed(() => editable.value && dirty.value && !validation.value);
  const canRestore = computed(() => editable.value && (dirty.value || recordRef.value.notice_customized));

  function loadLatest() {
    synchronizing = true;
    baseline.value = current();
    pendingRestore.value = null;
    draft.value = baseline.value.content;
    synchronizing = false;
  }

  function synchronize() {
    const latest = current();
    if (pendingRestore.value && sameScope(latest, pendingRestore.value) && !latest.customized) {
      loadLatest();
      return;
    }
    if (!baseline.value || !dirty.value || (sameScope(latest, baseline.value) && latest.content === draft.value)) {
      loadLatest();
    }
    // Dirty text keeps its original version/context until saved or explicitly discarded.
  }

  function save() {
    if (!canSave.value) return null;
    return {expected_version:baseline.value.version, context:baseline.value.context, content:draft.value};
  }

  function restore() {
    if (!canRestore.value) return null;
    if (!recordRef.value.notice_customized) {
      loadLatest();
      return null;
    }
    pendingRestore.value = {id:baseline.value.id, context:baseline.value.context};
    return {expected_version:baseline.value.version, context:baseline.value.context, content:null};
  }

  function discard() {
    if (!busy.value) loadLatest();
  }

  watch(() => [recordRef.value.id, recordRef.value.version, recordRef.value.notice_context,
    recordRef.value.notice, recordRef.value.notice_customized], synchronize, {immediate:true, flush:'sync'});
  watch(draft, () => {
    if (synchronizing) return;
    pendingRestore.value = null;
    const latest = current();
    if (!dirty.value || (sameScope(latest, baseline.value) && draft.value === latest.content)) loadLatest();
  }, {flush:'sync'});
  watch(busy, (value, previous) => {
    if (previous && !value) pendingRestore.value = null;
  }, {flush:'sync'});

  return {draft, dirty, stale, length, validation, lockReason, editable, canSave, canRestore, save, restore, discard};
}
