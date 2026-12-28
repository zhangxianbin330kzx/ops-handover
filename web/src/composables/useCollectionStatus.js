import {computed, onScopeDispose, ref, watch} from 'vue';
import {request} from '../api.js';

// 只轮询缓存元数据；后台采集和替换交接快照由独立接口负责。
export function useCollectionStatus(record, busy, active) {
  const status = ref(null), loading = ref(false), error = ref('');
  const scope = computed(() => JSON.stringify([active.value, record.value?.id, record.value?.version]));
  let sequence = 0, disposed = false;
  async function refresh() {
    if (disposed || !active.value || !record.value?.is_current || busy.value || loading.value) return false;
    const token = ++sequence, currentScope = scope.value;
    loading.value = true;
    try {
      const value = await request('/handovers/' + encodeURIComponent(record.value.id) + '/collection');
      if (disposed || token !== sequence || currentScope !== scope.value) return false;
      status.value = value; error.value = '';
      return true;
    } catch (failure) {
      if (!disposed && token === sequence && currentScope === scope.value) error.value = failure.message;
      return false;
    } finally {
      if (!disposed && token === sequence) loading.value = false;
    }
  }
  watch(scope, () => {
    ++sequence; status.value = null; error.value = ''; loading.value = false;
    refresh();
  }, {immediate:true});
  watch(busy, value => { if (!value && !status.value) refresh(); });
  const timer = setInterval(refresh, 30000);
  onScopeDispose(() => { disposed = true; ++sequence; clearInterval(timer); });
  return {status,loading,error,refresh};
}
