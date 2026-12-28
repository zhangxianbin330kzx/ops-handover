import {test} from 'node:test';
import assert from 'node:assert/strict';
import {effectScope, ref} from 'vue';
import {useBulkSelection} from '../src/composables/useBulkSelection.js';

function state(t) {
  const rows = ref([{id:'one',checked:false},{id:'two',checked:true},{id:'anomaly',bad:true,checked:false}]);
  const scope = ref('record:1|alerts|all|page:1'), effects = effectScope();
  const selection = effects.run(() => useBulkSelection(rows,scope));
  t.after(() => effects.stop());
  return {...selection,rows,scope};
}

test('single and batch saves preserve page selection while updating action counts', t => {
  const value = state(t);
  value.selectPage(true);
  assert.deepEqual(value.selectedIds.value, ['one','two','anomaly']);
  assert.deepEqual(value.uncheckedIds.value, ['one','anomaly']);
  assert.deepEqual(value.checkedIds.value, ['two']);
  value.rows.value = value.rows.value.map(item => ({...item,checked:item.id==='anomaly'?false:true}));
  assert.deepEqual(value.selectedIds.value, ['one','two','anomaly']);
  assert.deepEqual(value.uncheckedIds.value, ['anomaly']);
  assert.deepEqual(value.checkedIds.value, ['one','two']);
  assert.equal(value.allSelected.value, true);
  value.rows.value = value.rows.value.map(item => ({...item,checked:false,note:'已保存批注'}));
  assert.deepEqual(value.selectedIds.value, ['one','two','anomaly']);
  assert.deepEqual(value.uncheckedIds.value, ['one','two','anomaly']);
  assert.deepEqual(value.checkedIds.value, []);
});

test('inspection anomalies use the same selection and an unknown row cannot be selected', t => {
  const value = state(t);
  value.selectRow('missing',true);
  assert.deepEqual(value.selectedIds.value, []);
  value.selectRow('anomaly',true);
  value.selectRow('one',true);
  value.selectRow('one',true);
  assert.deepEqual(value.selectedIds.value, ['one','anomaly']);
  assert.equal(value.partlySelected.value, true);
  assert.equal(value.allSelected.value, false);
  value.selectPage(true);
  assert.deepEqual(value.selectedIds.value, ['one','two','anomaly']);
  assert.equal(value.partlySelected.value, false);
  value.selectPage(false);
  assert.deepEqual(value.selectedIds.value, []);
});

test('page, filter, module and snapshot changes clear selection immediately', t => {
  const value = state(t);
  for (const scope of ['record:1|alerts|all|page:2','record:1|alerts|unchecked|page:1','record:1|todos|all|page:1','record:2|todos|all|page:1']) {
    value.selectPage(true);
    value.scope.value = scope;
    assert.deepEqual(value.selectedIds.value, []);
    assert.equal(value.allSelected.value, false);
  }
});

test('refreshes remove missing selections, keep anomalies selected, and do not select new rows', t => {
  const value = state(t);
  value.selectPage(true);
  value.rows.value = [{id:'one',checked:true},{id:'new',checked:false}];
  assert.deepEqual(value.selectedIds.value, ['one']);
  value.rows.value = [{id:'one',checked:true,bad:true},{id:'two',checked:true},{id:'new',checked:false}];
  assert.deepEqual(value.selectedIds.value, ['one']);
  value.rows.value = [{id:'one',checked:true},{id:'two',checked:true}];
  assert.deepEqual(value.selectedIds.value, ['one']);
});

test('a failed save that leaves saved rows unchanged does not alter selection or check state', t => {
  const value = state(t);
  value.selectRow('one',true);
  // A recovery read returns the unchanged saved rows; no optimistic check is applied.
  value.rows.value = value.rows.value.map(item => ({...item}));
  assert.deepEqual(value.selectedIds.value, ['one']);
  assert.deepEqual(value.uncheckedIds.value, ['one']);
  assert.deepEqual(value.checkedIds.value, []);
  value.clearSelection();
  assert.deepEqual(value.selectedIds.value, []);
});
