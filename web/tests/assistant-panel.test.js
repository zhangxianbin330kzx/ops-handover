import {test} from 'node:test';
import assert from 'node:assert/strict';
import {effectScope, isReactive} from 'vue';
import {useAssistantPanel} from '../src/composables/useAssistantPanel.js';

test('the assistant module waits for activation, deduplicates loading and reuses the loaded component', async t => {
  const scope=effectScope();t.after(()=>scope.stop());
  let calls=0,finish;
  const state=scope.run(()=>useAssistantPanel(()=>{calls++;return new Promise(resolve=>{finish=resolve;});}));
  assert.equal(calls,0);
  assert.equal(state.component.value,null);
  const pending=state.load();
  await state.load();
  assert.equal(calls,1);
  assert.equal(state.loading.value,true);
  const component={name:'ConversationPanel'};
  finish({default:component});await pending;
  assert.equal(state.component.value,component);
  assert.equal(isReactive(state.component.value),false);
  assert.equal(state.loading.value,false);
  await state.load();assert.equal(calls,1);
});

test('a failed chunk load can be retried without showing internal error details', async t => {
  const scope=effectScope();t.after(()=>scope.stop());
  let calls=0;
  const component={name:'ConversationPanel'};
  const state=scope.run(()=>useAssistantPanel(async()=>{
    if (++calls===1) throw new Error('private loader details');
    return {default:component};
  }));
  await state.load();
  assert.equal(state.loading.value,false);
  assert.equal(state.component.value,null);
  assert.equal(state.error.value,'助手界面加载失败，请重试。');
  await state.load();
  assert.equal(calls,2);
  assert.equal(state.component.value,component);
  assert.equal(state.error.value,'');
});

test('a disposed launcher ignores a late module and cannot begin another load', async () => {
  const scope=effectScope();let finish,calls=0;
  const state=scope.run(()=>useAssistantPanel(()=>{calls++;return new Promise(resolve=>{finish=resolve;});}));
  const pending=state.load();scope.stop();
  finish({default:{name:'ConversationPanel'}});await pending;
  assert.equal(state.component.value,null);
  await state.load();assert.equal(calls,1);
});
