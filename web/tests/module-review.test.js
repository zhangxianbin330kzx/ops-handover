import {test} from 'node:test';
import assert from 'node:assert/strict';
import {effectScope, nextTick, ref, shallowRef} from 'vue';
import {useModuleReview} from '../src/composables/useModuleReview.js';

const eveningKeys = ['inspection', 'alerts', 'changes', 'todos'];
const morningKeys = ['inspection', 'alerts', 'todos'];

function record({handover='evening', phase='PENDING_CONFIRM', completed=[], counts={}} = {}) {
  const keys = handover === 'morning' ? morningKeys : eveningKeys;
  return {id:'handover-one', revision:1, round:1, version:1, handover, phase,
    summary:{groups:Object.fromEntries(keys.map(key => [key, {
      total:30, checked:completed.includes(key) ? 30 : 0, request_status:'ok', ...counts[key],
    }]))},
  };
}

function state(t, value=record(), options={}) {
  const recordRef = shallowRef(value), busy = ref(options.busy || false);
  const dirty = ref(options.dirty || false), readOnly = ref(options.readOnly || false);
  const scope = effectScope();
  const review = scope.run(() => useModuleReview(recordRef, {busy, readOnly, dirty}));
  t.after(() => scope.stop());
  function group(key, changes) {
    const previous = recordRef.value;
    recordRef.value = {...previous, version:previous.version+1,
      summary:{...previous.summary, groups:{...previous.summary.groups, [key]:{...previous.summary.groups[key], ...changes}}}};
  }
  return {...review, recordRef, busy, dirty, readOnly, group};
}

for (const [handover, keys] of [['evening', eveningKeys], ['morning', morningKeys]]) {
  test(handover+' exposes ordered modules and starts at the first unfinished one', t => {
    const review = state(t, record({handover, completed:['inspection']}));
    assert.deepEqual(review.modules.value.map(module => module.key), keys);
    assert.equal(review.activeKey.value, 'alerts');
    assert.equal(review.activeModule.value.title, '告警大屏监控');
    assert.equal(review.completedCount.value, 1);
    assert.equal(review.allComplete.value, false);
    assert.equal(review.notice.value, '');
    assert.deepEqual(review.modules.value[0], {key:'inspection', title:'北极星巡检情况', total:30, checked:30, complete:true});
  });
}

test('resuming all completed modules enters final without manufacturing a completion notice', t => {
  const review = state(t, record({completed:eveningKeys}));
  assert.equal(review.activeKey.value, 'final');
  assert.equal(review.activeModule.value, null);
  assert.equal(review.completedCount.value, 4);
  assert.equal(review.allComplete.value, true);
  assert.equal(review.notice.value, '');
});

test('each saved module advances in order, and the last completion opens final', async t => {
  const review = state(t);
  for (let index=0; index<eveningKeys.length; index++) {
    const key = eveningKeys[index], title = review.activeModule.value.title;
    assert.equal(review.activeKey.value, key);
    review.group(key, {checked:30});
    await nextTick();
    assert.equal(review.activeKey.value, eveningKeys[index+1] || 'final');
    assert.equal(review.completedCount.value, index+1);
    assert.match(review.notice.value, new RegExp(title+'已核对完成'));
  }
  assert.equal(review.allComplete.value, true);
  assert.match(review.notice.value, /全部模块已完成/);
});

test('completion uses full summary counts, never the visible page or filtered item count', async t => {
  const review = state(t, record({counts:{inspection:{checked:19}}}));
  review.recordRef.value = {...review.recordRef.value,
    items:[{key:'inspection',checked:true}], checks:{visible:true},
    visiblePage:{total:1, checked:1, page:2, page_size:20, q:'only one result'}};
  await nextTick();
  assert.equal(review.activeKey.value, 'inspection');
  assert.equal(review.activeModule.value.checked, 19);
  review.group('inspection', {checked:20});
  await nextTick();
  assert.equal(review.activeKey.value, 'inspection');
  assert.equal(review.activeModule.value.complete, false);
  review.group('inspection', {checked:30});
  await nextTick();
  assert.equal(review.activeKey.value, 'alerts');
});

test('failed or missing collection status cannot become complete from matching counts', t => {
  const value = record({completed:eveningKeys, counts:{inspection:{request_status:'failed'}, alerts:{request_status:undefined}}});
  const review = state(t, value);
  assert.equal(review.modules.value[0].complete, false);
  assert.equal(review.modules.value[1].complete, false);
  assert.equal(review.activeKey.value, 'inspection');
  assert.equal(review.completedCount.value, 2);
  assert.equal(review.allComplete.value, false);
});

test('empty source still requires its summary confirmation item to be checked', async t => {
  const review = state(t, record({counts:{inspection:{record_total:0, total:1, checked:0}}}));
  assert.equal(review.activeModule.value.complete, false);
  review.group('inspection', {checked:1});
  await nextTick();
  assert.equal(review.activeKey.value, 'alerts');
});

test('busy completion waits for the write to finish before advancing', async t => {
  const review = state(t);
  review.busy.value = true;
  review.group('inspection', {checked:30});
  await nextTick();
  assert.equal(review.activeKey.value, 'inspection');
  assert.equal(review.select('todos'), false);
  assert.match(review.notice.value, /正在保存/);
  review.busy.value = false;
  await nextTick();
  assert.equal(review.activeKey.value, 'alerts');
});

test('dirty completion waits for saved or discarded notes and preserves the pending advance', async t => {
  const review = state(t);
  review.busy.value = true;
  review.dirty.value = true;
  review.group('inspection', {checked:30});
  await nextTick();
  review.busy.value = false;
  await nextTick();
  assert.equal(review.activeKey.value, 'inspection');
  assert.equal(review.select('todos'), false);
  assert.equal(review.select('final'), false);
  assert.equal(review.continueReview(), false);
  assert.match(review.notice.value, /未保存批注/);
  review.recordRef.value = {...review.recordRef.value, version:9, notes:{last:'saved note'}};
  await nextTick();
  assert.equal(review.activeKey.value, 'inspection');
  review.dirty.value = false;
  await nextTick();
  assert.equal(review.activeKey.value, 'alerts');
  assert.match(review.notice.value, /北极星巡检情况已核对完成/);
});

test('undoing a completion while delayed cancels its pending advance', async t => {
  const review = state(t);
  review.dirty.value = true;
  review.group('inspection', {checked:30});
  await nextTick();
  review.group('inspection', {checked:29});
  await nextTick();
  review.dirty.value = false;
  await nextTick();
  assert.equal(review.activeKey.value, 'inspection');
  assert.equal(review.notice.value, '');
  review.group('inspection', {checked:30});
  await nextTick();
  assert.equal(review.activeKey.value, 'alerts');
});

test('manual revisit stays on a completed module until its completion changes again', async t => {
  const review = state(t, record({completed:['inspection']}));
  assert.equal(review.select('inspection'), true);
  review.busy.value = true;
  await nextTick();
  review.recordRef.value = {...review.recordRef.value, version:10, notes:{saved:'extra note'}};
  review.busy.value = false;
  await nextTick();
  assert.equal(review.activeKey.value, 'inspection');
  assert.equal(review.notice.value, '');
  review.group('inspection', {checked:29});
  await nextTick();
  assert.equal(review.activeKey.value, 'inspection');
  review.group('inspection', {checked:30});
  await nextTick();
  assert.equal(review.activeKey.value, 'alerts');
});

test('manual selection wins over a completion watcher that has not flushed yet', async t => {
  const review = state(t);
  review.group('inspection', {checked:30});
  assert.equal(review.select('inspection'), true);
  await nextTick();
  assert.equal(review.activeKey.value, 'inspection');
  assert.equal(review.notice.value, '');
});

test('automatic progress wraps to an earlier unfinished module', async t => {
  const review = state(t, record({completed:['alerts','changes']}));
  assert.equal(review.select('todos'), true);
  review.group('todos', {checked:30});
  await nextTick();
  assert.equal(review.activeKey.value, 'inspection');
  assert.match(review.notice.value, /当前待办已核对完成，接下来核对北极星巡检情况/);
});

test('final can be viewed early and continue returns to the first unfinished module', t => {
  const review = state(t, record({completed:['inspection']}));
  assert.equal(review.select('final'), true);
  assert.equal(review.activeModule.value, null);
  assert.equal(review.allComplete.value, false);
  assert.equal(review.continueReview(), true);
  assert.equal(review.activeKey.value, 'alerts');
});

test('continue stays on unfinished work and skips finished modules when reviewing them', t => {
  const review = state(t, record({completed:['inspection','alerts','changes']}));
  assert.equal(review.continueReview(), true);
  assert.equal(review.activeKey.value, 'todos');
  review.select('inspection');
  assert.equal(review.continueReview(), true);
  assert.equal(review.activeKey.value, 'todos');
  assert.equal(review.select('not-a-module'), false);
  assert.equal(review.activeKey.value, 'todos');
});

for (const field of ['id','revision','round']) {
  test(field+' changes reset a clean view to the first unfinished module', async t => {
    const review = state(t, record({completed:['inspection']}));
    review.select('todos');
    const next = record({completed:['inspection','alerts']});
    next[field] = field === 'id' ? 'handover-two' : 2;
    review.recordRef.value = next;
    await nextTick();
    assert.equal(review.activeKey.value, 'changes');
    assert.equal(review.notice.value, '');
  });

  test(field+' changes keep a dirty workspace without carrying pending progress', async t => {
    const review = state(t, record({completed:['inspection']}));
    review.select('todos');
    review.dirty.value = true;
    review.group('todos', {checked:30});
    await nextTick();
    const next = record({completed:['inspection','alerts']});
    next[field] = field === 'id' ? 'handover-two' : 2;
    review.recordRef.value = next;
    await nextTick();
    assert.equal(review.activeKey.value, 'todos');
    review.dirty.value = false;
    await nextTick();
    assert.equal(review.activeKey.value, 'todos');
    assert.equal(review.notice.value, '');
  });
}

test('record version alone does not reset a manually selected module', async t => {
  const review = state(t);
  review.select('todos');
  review.recordRef.value = {...review.recordRef.value, version:20};
  await nextTick();
  assert.equal(review.activeKey.value, 'todos');
});

test('read-only history starts with the first module and never advances automatically', async t => {
  const review = state(t, record({completed:eveningKeys}), {readOnly:true});
  assert.equal(review.activeKey.value, 'inspection');
  review.group('inspection', {checked:29});
  await nextTick();
  review.group('inspection', {checked:30});
  await nextTick();
  assert.equal(review.activeKey.value, 'inspection');
  assert.equal(review.notice.value, '');
  assert.equal(review.select('todos'), true);
  assert.equal(review.select('final'), true);
});

for (const phase of ['DRAFT','READY','REJECTED','CONFIRMED','CONFIRMED_WITH_NOTE']) {
  test(phase+' never automatically advances when counts change', async t => {
    const review = state(t, record({phase}));
    review.group('inspection', {checked:30});
    await nextTick();
    assert.equal(review.activeKey.value, 'inspection');
    assert.equal(review.notice.value, '');
    review.recordRef.value = {...review.recordRef.value, phase:'PENDING_CONFIRM'};
    await nextTick();
    assert.equal(review.activeKey.value, 'inspection');
  });
}

test('changing to read-only clears delayed progress while preserving the dirty workspace', async t => {
  const review = state(t, record({completed:['inspection']}));
  review.dirty.value = true;
  review.group('alerts', {checked:30});
  await nextTick();
  review.readOnly.value = true;
  await nextTick();
  assert.equal(review.activeKey.value, 'alerts');
  review.dirty.value = false;
  await nextTick();
  assert.equal(review.activeKey.value, 'alerts');
});

test('phase change cancels delayed completion before unsaved notes are cleared', async t => {
  const review = state(t);
  review.dirty.value = true;
  review.group('inspection', {checked:30});
  await nextTick();
  review.recordRef.value = {...review.recordRef.value, phase:'REJECTED'};
  await nextTick();
  review.dirty.value = false;
  await nextTick();
  assert.equal(review.activeKey.value, 'inspection');
});

test('initially absent record does not report all complete and initializes when loaded', async t => {
  const review = state(t, null);
  assert.deepEqual(review.modules.value, []);
  assert.equal(review.allComplete.value, false);
  review.recordRef.value = record({handover:'morning', completed:['inspection','alerts']});
  await nextTick();
  assert.equal(review.activeKey.value, 'todos');
  assert.equal(review.notice.value, '');
});

for (const field of ['revision','round']) {
  test('completed '+field+' change preserves the module containing an unsaved draft', async t => {
    const review = state(t, record({completed:eveningKeys}));
    review.select('alerts');
    review.dirty.value = true;
    await nextTick();
    review.recordRef.value = {...record({completed:eveningKeys, phase:'CONFIRMED'}), [field]:2};
    await nextTick();
    assert.equal(review.activeKey.value, 'alerts');
    assert.equal(review.activeModule.value.title, '告警大屏监控');
    assert.equal(review.allComplete.value, true);
    assert.equal(review.select('final'), false);
    review.dirty.value = false;
    await nextTick();
    assert.equal(review.activeKey.value, 'alerts');
    assert.equal(review.select('final'), true);
    assert.equal(review.activeKey.value, 'final');
  });
}

test('a dirty module removed by a shift change falls back to a workspace, not final', async t => {
  const review = state(t, record({completed:eveningKeys}));
  review.select('changes');
  review.dirty.value = true;
  await nextTick();
  review.recordRef.value = {...record({handover:'morning', completed:morningKeys, phase:'CONFIRMED'}), revision:2};
  await nextTick();
  assert.equal(review.activeKey.value, 'inspection');
  assert.equal(review.allComplete.value, true);
  assert.equal(review.select('final'), false);
  review.dirty.value = false;
  await nextTick();
  assert.equal(review.activeKey.value, 'inspection');
  assert.equal(review.continueReview(), true);
  assert.equal(review.activeKey.value, 'final');
});

test('batch is a required acknowledgment even when its data is unavailable', async t => {
  const value=record({completed:eveningKeys});
  value.summary.groups.batch={total:1,checked:0,request_status:'unconfigured'};
  const review=state(t,value);
  assert.deepEqual(review.modules.value.map(item=>item.key),['inspection','alerts','batch','changes','todos']);
  assert.equal(review.activeKey.value,'batch');
  assert.equal(review.allComplete.value,false);
  review.group('batch',{checked:1});await nextTick();
  assert.equal(review.activeKey.value,'final');
  assert.equal(review.recordRef.value.summary.groups.batch.request_status,'unconfigured');
});
