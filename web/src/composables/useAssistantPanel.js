import {onScopeDispose, ref, shallowRef} from 'vue';

// The conversation module and its styles are fetched only after the first open.
export function useAssistantPanel(importPanel = () => import('../components/AiAssistantPanel.vue')) {
  const component = shallowRef(null), loading = ref(false), error = ref('');
  let disposed = false;
  onScopeDispose(() => { disposed = true; });

  async function load() {
    if (disposed || loading.value || component.value) return;
    loading.value = true; error.value = '';
    try {
      const module = await importPanel();
      if (!disposed) component.value = module.default;
    } catch {
      if (!disposed) error.value = '助手界面加载失败，请重试。';
    } finally {
      if (!disposed) loading.value = false;
    }
  }
  return {component, loading, error, load};
}
