import {computed, ref, watch} from 'vue';

export function useBulkSelection(rows, scope) {
  const selected = ref([]);
  const eligible = rows;
  const selectedRows = computed(() => eligible.value.filter(item => selected.value.includes(item.id)));
  const selectedIds = computed(() => selectedRows.value.map(item => item.id));
  const uncheckedIds = computed(() => selectedRows.value.filter(item => !item.checked).map(item => item.id));
  const checkedIds = computed(() => selectedRows.value.filter(item => item.checked).map(item => item.id));
  const allSelected = computed(() => eligible.value.length > 0 && selectedIds.value.length === eligible.value.length);
  const partlySelected = computed(() => selectedIds.value.length > 0 && !allSelected.value);

  function clearSelection() { selected.value = []; }
  function selectRow(id, checked) {
    if (checked && !eligible.value.some(item => item.id === id)) return;
    selected.value = checked ? [...new Set([...selected.value,id])] : selected.value.filter(value => value !== id);
  }
  function selectPage(checked) { selected.value = checked ? eligible.value.map(item => item.id) : []; }

  // Saving a check or note replaces rows, but does not change the selection scope.
  watch(scope, clearSelection, {flush:'sync'});
  watch(eligible, items => {
    const ids = new Set(items.map(item => item.id));
    selected.value = selected.value.filter(id => ids.has(id));
  }, {flush:'sync'});

  return {eligible, selectedIds, uncheckedIds, checkedIds, allSelected, partlySelected, selectRow, selectPage, clearSelection};
}
