import {test} from 'node:test';
import assert from 'node:assert/strict';
import {effectScope, ref, shallowRef} from 'vue';
import {useNoticeDraft} from '../src/composables/useNoticeDraft.js';

function record(changes={}) {
  return {id:'handover-one', version:4, notice_context:'v1:round1:pending', notice:'自动生成正文\n第二行',
    notice_generated:'自动生成正文\n第二行', notice_customized:false, notice_editable:true, notice_lock_reason:'', ...changes};
}
function editor(t, changes={}, options={}) {
  const recordRef = shallowRef(record(changes)), busy = ref(false), readOnly = ref(!!options.readOnly);
  const scope = effectScope(), state = scope.run(() => useNoticeDraft(recordRef, {busy, readOnly}));
  t.after(() => scope.stop());
  const update = values => { recordRef.value = {...recordRef.value, ...values}; };
  return {...state, recordRef, busy, readOnly, update};
}

test('loads generated text and captures its version and stage for saving', t => {
  const state = editor(t);
  assert.equal(state.draft.value, state.recordRef.value.notice);
  assert.equal(state.dirty.value, false);
  assert.equal(state.canSave.value, false);
  state.draft.value = '  手工正文\n第二行  \n';
  assert.deepEqual(state.save(), {expected_version:4, context:'v1:round1:pending', content:'  手工正文\n第二行  \n'});
  assert.equal(state.dirty.value, true);
});

test('successful exact-text acknowledgement cleans draft and advances its version', t => {
  const state = editor(t);
  state.draft.value = ' 修改正文\n';
  state.busy.value = true;
  state.update({version:5, notice:' 修改正文\n', notice_customized:true});
  state.busy.value = false;
  assert.equal(state.dirty.value, false);
  assert.equal(state.stale.value, false);
  state.draft.value += '再补充';
  assert.equal(state.save().expected_version, 5);
});

test('a failed save preserves text, including leading and trailing whitespace', t => {
  const state = editor(t);
  state.draft.value = '\n  保留草稿  \n';
  const payload = state.save();
  state.busy.value = true;
  state.update({});
  state.busy.value = false;
  assert.equal(state.draft.value, payload.content);
  assert.equal(state.dirty.value, true);
  assert.deepEqual(state.save(), payload);
});

test('server normalization is not mistaken for exact-text save acknowledgement', t => {
  const state = editor(t);
  state.draft.value = ' 保留空白 ';
  state.update({version:5, notice:'保留空白', notice_customized:true});
  assert.equal(state.draft.value, ' 保留空白 ');
  assert.equal(state.dirty.value, true);
  assert.equal(state.stale.value, true);
  assert.equal(state.save(), null);
});

for (const change of [
  {version:5},
  {notice_context:'v1:round1:confirmed', notice:'新的阶段正文'},
  {id:'another-handover', version:1, notice:'另一份交接'},
  {notice:'其他人保存的新正文'},
]) test('changed server state keeps a dirty draft and blocks stale writes: '+JSON.stringify(change), t => {
  const state = editor(t);
  state.draft.value = '尚未保存的原始草稿';
  state.update(change);
  assert.equal(state.draft.value, '尚未保存的原始草稿');
  assert.equal(state.dirty.value, true);
  assert.equal(state.stale.value, true);
  assert.equal(state.canSave.value, false);
  assert.equal(state.canRestore.value, false);
  assert.equal(state.save(), null);
  assert.equal(state.restore(), null);
  state.discard();
  assert.equal(state.draft.value, state.recordRef.value.notice);
  assert.equal(state.dirty.value, false);
  assert.equal(state.stale.value, false);
});

test('clean records follow updated content and use the newly loaded baseline', t => {
  const state = editor(t);
  state.update({version:7, notice_context:'new-stage', notice:'最新正文'});
  assert.equal(state.draft.value, '最新正文');
  state.draft.value = '修改最新正文';
  assert.deepEqual(state.save(), {expected_version:7, context:'new-stage', content:'修改最新正文'});
});

test('read-only or locked transitions preserve dirty copyable text and prevent writes', t => {
  const state = editor(t);
  state.draft.value = '需要复制的草稿';
  state.readOnly.value = true;
  assert.equal(state.draft.value, '需要复制的草稿');
  assert.equal(state.dirty.value, true);
  assert.match(state.lockReason.value, /历史消息只读/);
  assert.equal(state.save(), null);
  assert.equal(state.restore(), null);
  state.readOnly.value = false;
  state.update({notice_editable:false, notice_lock_reason:'本阶段任务已生成，正文已锁定。'});
  assert.equal(state.draft.value, '需要复制的草稿');
  assert.equal(state.lockReason.value, '本阶段任务已生成，正文已锁定。');
  assert.equal(state.editable.value, false);
});

test('restoring an uncustomized local draft needs no backend write', t => {
  const state = editor(t);
  state.draft.value = '本地修改';
  assert.equal(state.restore(), null);
  assert.equal(state.draft.value, state.recordRef.value.notice);
  assert.equal(state.dirty.value, false);
});

test('restoring customized text waits for same-scope uncustomized acknowledgement', t => {
  const state = editor(t, {notice:'已保存修改版', notice_customized:true});
  state.draft.value = '尚未保存的修改版';
  assert.deepEqual(state.restore(), {expected_version:4, context:'v1:round1:pending', content:null});
  assert.equal(state.draft.value, '尚未保存的修改版');
  assert.equal(state.dirty.value, true);
  state.busy.value = true;
  state.update({version:5, notice:state.recordRef.value.notice_generated, notice_customized:false});
  state.busy.value = false;
  assert.equal(state.draft.value, '自动生成正文\n第二行');
  assert.equal(state.dirty.value, false);
});

test('failed restore retains unsaved text and permits retry from the same version', t => {
  const state = editor(t, {notice:'已保存修改版', notice_customized:true});
  state.draft.value = '恢复失败也要保留';
  const payload = state.restore();
  state.busy.value = true;
  state.update({});
  state.busy.value = false;
  assert.equal(state.draft.value, '恢复失败也要保留');
  assert.equal(state.dirty.value, true);
  assert.deepEqual(state.restore(), payload);
});

test('restore does not drop text when the response belongs to a different stage', t => {
  const state = editor(t, {notice:'已保存修改版', notice_customized:true});
  state.draft.value = '旧阶段草稿';
  state.restore();
  state.busy.value = true;
  state.update({version:5, notice_context:'different-stage', notice:'另一个阶段自动消息', notice_customized:false});
  state.busy.value = false;
  assert.equal(state.draft.value, '旧阶段草稿');
  assert.equal(state.stale.value, true);
  assert.equal(state.canSave.value, false);
});

test('restore failure cannot make a later unrelated update discard a dirty draft', t => {
  const state = editor(t, {notice:'已保存修改版', notice_customized:true});
  state.draft.value = '保留这份草稿';
  state.restore();
  state.busy.value = true;
  state.busy.value = false;
  state.update({version:6, notice:'后来恢复的自动消息', notice_customized:false});
  assert.equal(state.draft.value, '保留这份草稿');
  assert.equal(state.stale.value, true);
});

test('blank text is rejected and the limit counts Unicode characters without trimming saved content', t => {
  const state = editor(t);
  state.draft.value = ' \n\t ';
  assert.match(state.validation.value, /不能为空/);
  assert.equal(state.save(), null);
  state.draft.value = '字'.repeat(100000);
  assert.equal(state.validation.value, '');
  assert.equal(state.save().content.length, 100000);
  state.draft.value = '字'.repeat(100001);
  assert.match(state.validation.value, /最多 100000/);
  assert.equal(state.save(), null);
  state.draft.value = '🙂'.repeat(100000);
  assert.equal(state.length.value, 100000);
  assert.equal(state.validation.value, '');
});

test('busy prevents save, restore and discard while keeping the original draft', t => {
  const state = editor(t, {notice:'修改版', notice_customized:true});
  state.draft.value = '正在提交的草稿';
  state.busy.value = true;
  assert.equal(state.save(), null);
  assert.equal(state.restore(), null);
  state.discard();
  assert.equal(state.draft.value, '正在提交的草稿');
  assert.equal(state.editable.value, false);
});
