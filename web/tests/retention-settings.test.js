import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {compileScript, parse} from '@vue/compiler-sfc';
import {createRenderer, h, nextTick, shallowReactive} from 'vue';
import {renderToString} from 'vue/server-renderer';

const {descriptor}=parse(readFileSync(new URL('../src/components/RetentionSettings.vue',import.meta.url),'utf8'));
async function load(inlineTemplate) {
  const code=compileScript(descriptor,{id:'retention-settings',inlineTemplate}).content
    .replace(/from ['"]vue['"]/g,'from '+JSON.stringify(import.meta.resolve('vue')))
    .replace("'../domain/handover.js'",JSON.stringify(new URL('../src/domain/handover.js',import.meta.url).href));
  return (await import('data:text/javascript;base64,'+Buffer.from(code).toString('base64'))).default;
}
const [withTemplate,withSetup]=await Promise.all([load(true),load(false)]);
const settings=()=>({enabled:true,retention_days:14,version:2,cutoff_date:'2026-10-27',eligible_count:8,protected_count:2,
  worker:{status:'online',last_seen_at:'2026-11-09T08:00:00+08:00'},last_run_at:'2026-11-09T08:00:00+08:00',
  last_deleted_count:3,last_skipped_count:2,next_due_at:'2026-11-09T09:00:00+08:00',message:'等待下一次清理。'});
function mounted(t, initial={}) {
  const props=shallowReactive({settings:settings(),busy:false,...initial}),events=[],saves=[];
  let api;
  const Component={...withSetup,setup(props,ctx) {api=withSetup.setup(props,ctx);return ()=>null;}};
  const renderer=createRenderer({createComment:()=>({}),createText:()=>({}),createElement:()=>({}),insert:()=>{},remove:()=>{},
    setText:()=>{},setElementText:()=>{},patchProp:()=>{},parentNode:()=>null,nextSibling:()=>null});
  const Wrapper={setup:()=>()=>h(Component,{...props,onDirty:value=>events.push(value),onSave:value=>saves.push(value)})};
  const root={};renderer.render(h(Wrapper),root);
  const unmount=()=>renderer.render(null,root);t.after(unmount);
  return {api,props,events,saves,unmount};
}

test('saved settings identify irreversible deletion, retained dates and protected sending records',async()=>{
  const html=await renderToString(h(withTemplate,{settings:settings()}));
  assert.match(html,/按交接日期计算，含今天/);assert.match(html,/保留近 14 天/);
  assert.match(html,/回收站及关联数据/);assert.match(html,/永久删除，不可恢复/);
  assert.match(html,/已保存范围：2026-10-27 起的记录/);assert.match(html,/到期 8 条 · 发送中暂缓 2 条/);
  assert.doesNotMatch(html,/默认保留|拟保留/);assert.match(html,/最近清理/);assert.match(html,/已删除 3 条/);
  assert.match(html,/自动清理任务：在线/);assert.match(html,/计划清理/);assert.doesNotMatch(html,/立即删除|立即清理/);
});

test('unconfirmed task status never asserts a stopped service or promises the saved cleanup time',async()=>{
  for (const [status,label] of [['unknown','未收到运行状态'],['offline','运行状态更新超时']]) {
    const html=await renderToString(h(withTemplate,{settings:{...settings(),worker:{status}}}));
    assert.ok(html.includes('自动清理任务：'+label));
    assert.doesNotMatch(html,/服务|尚未启动|未运行|下次清理|计划清理/);
    assert.match(html,/最近清理/);assert.match(html,/已删除 3 条/);
  }
  for (const status of ['online','offline','unknown']) {
    const html=await renderToString(h(withTemplate,{settings:{...settings(),enabled:false,worker:{status}}}));
    assert.match(html,/自动清理：已关闭/);
    assert.doesNotMatch(html,/自动清理任务：|计划清理|class="error-message"/);
  }
});

test('shortening requires a second step and explicit acknowledgment before emitting one versioned settings save',t=>{
  const {api,events,saves}=mounted(t);
  api.days.value=7;assert.equal(events.at(-1),true);
  api.beginSave();assert.deepEqual(saves,[]);
  assert.equal(api.review.value.cutoff_date,'2026-11-03');
  api.confirmSave();assert.deepEqual(saves,[]);
  api.acknowledged.value=true;api.confirmSave();api.confirmSave();
  assert.deepEqual(saves,[{enabled:true,retention_days:7,expected_version:2}]);
  assert.equal(api.review.value,null);assert.equal(events.at(-1),true);
});

test('date boundaries count today as one day and do not use the browser timezone',async t=>{
  const {api,props}=mounted(t);
  api.days.value=1;assert.equal(api.cutoffDate.value,'2026-11-09');
  api.days.value=30;assert.equal(api.cutoffDate.value,'2026-10-11');
  props.settings={...settings(),retention_days:14,cutoff_date:'2024-02-17'};
  await nextTick();
  api.days.value=1;assert.equal(api.cutoffDate.value,'2024-03-01');
  api.days.value=2;assert.equal(api.cutoffDate.value,'2024-02-29');
});

test('invalid or busy edits never open confirmation or emit a save',async t=>{
  const {api,props,saves}=mounted(t);
  for (const value of ['',0,-1,1.5,3651,'1e2','abc']) {
    api.days.value=value;assert.match(api.validation.value,/1—3650/);api.beginSave();assert.equal(api.review.value,null);
  }
  api.days.value=3650;assert.equal(api.validation.value,'');api.beginSave();assert.ok(api.review.value);
  api.acknowledged.value=true;props.busy=true;await nextTick();api.confirmSave();assert.deepEqual(saves,[]);
  api.cancelReview();api.beginSave();assert.equal(api.review.value,null);
});

test('draft changes invalidate prior acknowledgment and saving failure retains the unsaved guard',t=>{
  const {api,events,saves}=mounted(t);
  api.days.value=7;api.beginSave();api.acknowledged.value=true;
  api.days.value=1;assert.equal(api.review.value,null);assert.equal(api.acknowledged.value,false);
  api.confirmSave();assert.deepEqual(saves,[]);
  api.beginSave();api.acknowledged.value=true;api.confirmSave();
  assert.equal(api.days.value,1);assert.equal(api.dirty.value,true);assert.equal(events.at(-1),true);
  api.beginSave();api.confirmSave();assert.equal(saves.length,1);
});

test('successful server update restores saved state and invalidates an older pending confirmation',async t=>{
  const {api,props,events,saves}=mounted(t);
  api.days.value=7;api.beginSave();api.acknowledged.value=true;
  props.settings={...settings(),version:3,retention_days:30,cutoff_date:'2026-10-11'};await nextTick();
  assert.equal(api.days.value,30);assert.equal(api.review.value,null);assert.equal(events.at(-1),false);
  api.confirmSave();assert.deepEqual(saves,[]);
});

test('disabling requires confirmation, and restore or unmount removes the unsaved guard',t=>{
  const {api,events,saves,unmount}=mounted(t);
  api.enabled.value=false;api.beginSave();assert.deepEqual(saves,[]);
  api.confirmSave();assert.deepEqual(saves,[{enabled:false,retention_days:14,expected_version:2}]);
  api.restore();assert.equal(api.enabled.value,true);assert.equal(events.at(-1),false);
  api.days.value=30;assert.equal(events.at(-1),true);unmount();assert.equal(events.at(-1),false);
});
