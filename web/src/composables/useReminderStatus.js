import {computed, onScopeDispose, ref, watch} from 'vue';
import {request} from '../api.js';

export function useReminderStatus(record, busy) {
  const status = ref(null), loading = ref(false), error = ref('');
  const scope = computed(() => JSON.stringify([record.value?.id, record.value?.revision, record.value?.round, record.value?.phase]));
  let sequence = 0, disposed = false;

  async function refresh() {
    if (disposed || !record.value?.id || busy.value || loading.value) return false;
    const token = ++sequence, id = record.value.id;
    loading.value = true;
    try {
      const value = await request('/handovers/' + encodeURIComponent(id) + '/reminder');
      if (disposed || token !== sequence) return false;
      status.value = value;
      error.value = '';
      return true;
    } catch (failure) {
      if (!disposed && token === sequence) error.value = failure.message;
      return false;
    } finally {
      if (!disposed && token === sequence) loading.value = false;
    }
  }

  watch(scope, () => {
    ++sequence;
    status.value = null; error.value = ''; loading.value = false;
    refresh();
  }, {immediate:true});
  watch(busy, value => { if (!value && !status.value) refresh(); });
  const timer = setInterval(() => {
    if (record.value?.phase === 'PENDING_CONFIRM') return refresh();
  }, 15000);
  onScopeDispose(() => { disposed = true; ++sequence; clearInterval(timer); });

  return {status,loading,error,refresh};
}
