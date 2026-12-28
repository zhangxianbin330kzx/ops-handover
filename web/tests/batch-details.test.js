import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {compileScript, compileTemplate, parse} from '@vue/compiler-sfc';
import {createRenderer, h, nextTick, proxyRefs, shallowReactive} from 'vue';
import {renderToString} from 'vue/server-renderer';

const compiledUrls=new Map();
function compileComponent(file) {
  if (compiledUrls.has(file.href)) return compiledUrls.get(file.href);
  const {descriptor}=parse(readFileSync(file,'utf8'));
  const id=file.pathname.split('/').at(-1).replace('.vue','-test');
  const script=compileScript(descriptor,{id});
  const template=compileTemplate({source:descriptor.template.content,filename:file.pathname,id,
    compilerOptions:{bindingMetadata:script.bindings}});
  assert.deepEqual(template.errors,[]);
  const code=(script.content.replace('export default','const Component =')+'\n'+template.code+
    '\nComponent.render=render;export default Component;')
    .replace(/from ['"]([^'"]+)['"]/g,(_,path)=>'from '+JSON.stringify(path.endsWith('.vue')
      ? compileComponent(new URL(path,file)) : path.startsWith('.') ? new URL(path,file).href : import.meta.resolve(path)));
  const url='data:text/javascript;base64,'+Buffer.from(code).toString('base64');
  compiledUrls.set(file.href,url);return url;
}
const batchFile=new URL('../src/components/BatchDetails.vue',import.meta.url);
const reasonFile=new URL('../src/components/ExceptionReasons.vue',import.meta.url);
const BatchDetails=(await import(compileComponent(batchFile))).default;
const ExceptionReasons=(await import(compileComponent(reasonFile))).default;
const row=(values={})=>({system:'ORDER',region:'ROOM_A',is_abnormal:true,job_remains:4,ignore_detail:'',
  abnormal_detail:'失败:batch1 batch2 逾期未开始:batch3 逾期未结束:batch4',...values});
const reason=(values={})=>({id:'reason-a',group:'batch',system:'ORDER',region:'ROOM_A',title:'共同标题',reason:'',...values});
const record=(items=[reason()],values={})=>({id:'record-one',revision:1,version:1,phase:'DRAFT',exception_items:items,...values});
const mainRows=html=>[...html.matchAll(/<tr class="batch-main-row[^\"]*"[^>]*>(.*?)<\/tr>/gs)].map(match=>match[1]);
const nameLists=html=>[...html.matchAll(/<ul class="batch-name-list"[^>]*>(.*?)<\/ul>/gs)].map(match=>match[1]).join('');
async function render(rows,configure=()=>{},props={}) {
  const Component={...BatchDetails,setup(componentProps,context) {
    const api=BatchDetails.setup(componentProps,context);configure(api);return api;
  }};
  return renderToString(h(Component,{rows,...props}));
}
function findReason(vnode) {
  if (Array.isArray(vnode)) {
    for (const item of vnode) { const found=findReason(item);if (found) return found; }
  } else if (vnode && typeof vnode==='object') {
    if (vnode.type===ExceptionReasons) return vnode;
    return findReason(vnode.children);
  }
  return null;
}
function mounted(t,overrides={}) {
  const props=shallowReactive({rows:[row(),row({region:'ROOM_B'})],record:record([reason(),reason({id:'reason-b',region:'ROOM_B'})]),
    busy:false,editable:true,saveReasons:async()=>true,...overrides});
  const events=[];let api,reasonApi,reasonProps;
  const Reason={...ExceptionReasons,setup(componentProps,context) {
    reasonProps=componentProps;reasonApi=ExceptionReasons.setup(componentProps,context);return ()=>null;
  }};
  const Component={...BatchDetails,setup(componentProps,context) {
    api=BatchDetails.setup(componentProps,context);
    const state=proxyRefs(api),cache=[];
    // Evaluate the real parent template to retain its child props, key and dirty listener.
    // The real child setup runs without a host DOM; saving and lifecycle guards remain active.
    return () => {
      const child=findReason(BatchDetails.render(state,cache,componentProps,state,{},{}));
      return child ? h(Reason,{...child.props,key:child.key}) : null;
    };
  }};
  const renderer=createRenderer({createComment:()=>({}),createText:()=>({}),createElement:()=>({}),
    insert:()=>{},remove:()=>{},setText:()=>{},setElementText:()=>{},patchProp:()=>{},parentNode:()=>null,nextSibling:()=>null});
  const Wrapper={setup:()=>()=>h(Component,{...props,onDirty:value=>events.push(value)})};
  const root={};renderer.render(h(Wrapper),root);
  const unmount=()=>renderer.render(null,root);t.after(unmount);
  return {api,props,events,unmount,get reasonApi(){return reasonApi;},get reasonProps(){return reasonProps;}};
}

test('one system-room row can show all three issue categories while a normal row shows none',async()=>{
  const html=await render([row(),row({system:'NORMAL',is_abnormal:false,abnormal_detail:'',job_remains:0})]);
  for (const label of ['失败','逾期未开始','逾期未结束','忽略批次','未完成批次']) assert.ok(html.includes('<th'+(label==='未完成批次'?' class="batch-number"':'')+'>'+label+'</th>'));
  const [abnormal,normal]=mainRows(html);assert.equal(mainRows(html).length,2);
  assert.match(abnormal,/class="batch-count failed"[^>]*>2 个<\/span>/);
  assert.match(abnormal,/class="batch-count overdue_start"[^>]*>1 个<\/span>/);
  assert.match(abnormal,/class="batch-count overdue_end"[^>]*>1 个<\/span>/);
  assert.equal((normal.match(/class="batch-none">无/g)||[]).length,4);
  assert.match(normal,/已完成/);assert.doesNotMatch(normal,/batch-count|batch-toggle/);
  assert.doesNotMatch(html,/batch-expanded-row|batch-name-list|batch-issue-card/);
});

test('a single open exposes every category and only that row ignored list; toggle closes the whole detail',async()=>{
  const rows=[row({ignore_detail:'ignored-A1\nignored-A2'}),row({region:'ROOM_B',ignore_detail:'ignored-B-private'})];
  const closed=await render(rows);assert.doesNotMatch(closed,/ignored-A1|ignored-B-private/);
  const opened=await render(rows,api=>{api.open(api.rows.value[0]);api.open(api.rows.value[0]);});
  assert.equal((opened.match(/class="batch-expanded-row"/g)||[]).length,1);
  for (const name of ['batch1','batch2','batch3','batch4']) assert.ok(nameLists(opened).includes('<li>'+name+'</li>'));
  assert.match(opened,/本机房忽略批次/);assert.match(opened,/ignored-A1\nignored-A2/);assert.doesNotMatch(opened,/ignored-B-private/);
  assert.doesNotMatch(opened,/batch-ignore-row|忽略批次明细/);
  const toggled=await render(rows,api=>{api.toggle(api.rows.value[0]);api.toggle(api.rows.value[0]);});
  assert.doesNotMatch(toggled,/batch-expanded-row|ignored-A1/);
  const switched=await render(rows,api=>{api.open(api.rows.value[0]);api.toggle(api.rows.value[1]);});
  assert.match(switched,/ignored-B-private/);assert.doesNotMatch(switched,/ignored-A1/);
});

test('unknown details remain unresolved and inconsistent source flags retain their warning',async()=>{
  const input=[row({system:'OFFICIAL_ABNORMAL',abnormal_detail:''}),
    row({system:'DESCRIPTION_ONLY',is_abnormal:false,abnormal_detail:'未知问题说明'}),
    row({system:'UNPARSED',abnormal_detail:'失败:known-batch 未知类型:other-batch'})];
  const before=structuredClone(input),html=await render(input);
  assert.match(html,/异常 <strong>2 组/);
  const [missing,inconsistent,unparsed]=mainRows(html);
  assert.equal((missing.match(/>待核实<\/span>/g)||[]).length,3);
  assert.equal((inconsistent.match(/>待核实<\/span>/g)||[]).length,3);
  assert.match(unparsed,/class="batch-count failed"[^>]*>1 个<\/span>/);
  assert.equal((unparsed.match(/>待核实<\/span>/g)||[]).length,2);
  const missingOpen=await render(input,api=>api.open(api.rows.value[0]));assert.match(missingOpen,/接口标记异常，未提供异常明细/);
  const inconsistentOpen=await render(input,api=>api.open(api.rows.value[1]));
  assert.match(inconsistentOpen,/异常描述与接口状态不一致，请核实/);assert.match(inconsistentOpen,/未知问题说明/);
  assert.match(inconsistentOpen,/存在未识别的异常描述/);assert.doesNotMatch(inconsistentOpen,/无异常/);
  assert.deepEqual(input,before);
});

test('an expanded long list retains all 120 batch names without pagination or truncation',async()=>{
  const names=Array.from({length:120},(_,index)=>'batch-'+index);
  const html=await render([row({abnormal_detail:'失败:'+names.join(' ')})],api=>api.open(api.rows.value[0]));
  const list=nameLists(html);assert.equal((list.match(/<li>/g)||[]).length,120);
  for (const name of names) assert.ok(list.includes('<li>'+name+'</li>'));
  assert.match(html,/120 个/);assert.match(html,/批次单号列表，可上下滚动/);
  assert.doesNotMatch(html,/再显示|还有 104|分页加载/);
});

test('long batch names and ignored details remain complete escaped text within their row',async()=>{
  const name='long-'.repeat(80)+'<script>x</script>';
  const ignored='忽略原文\n'+('保留完整内容 '.repeat(60))+'<img src=x onerror=alert(1)>';
  const html=await render([row({abnormal_detail:'失败:'+name,ignore_detail:ignored})],api=>api.open(api.rows.value[0]));
  assert.ok(html.includes('保留完整内容 '.repeat(60)));assert.match(html,/忽略批次列表，可上下滚动/);
  assert.match(nameLists(html),/&lt;script&gt;x&lt;\/script&gt;/);assert.match(html,/&lt;img src=x onerror=alert\(1\)&gt;/);
  assert.doesNotMatch(html,/<(?:script|img)\b/);
});

test('read-only reasons match both system and room, never the display title or another module',async()=>{
  const selected=record([reason({reason:'ROOM_A 已保存原因'}),reason({id:'other-room',region:'ROOM_B',reason:'其他机房原因'}),
    reason({id:'other-system',system:'OTHER',reason:'其他系统原因'}),reason({id:'inspection',group:'inspection',reason:'巡检原因'})]);
  const html=await render([row(),row({region:'ROOM_B'})],api=>api.open(api.rows.value[0]),{record:selected,editable:false});
  assert.match(html,/批次异常原因/);assert.match(html,/ROOM_A 已保存原因/);
  assert.doesNotMatch(html,/其他机房原因|其他系统原因|巡检原因|<textarea|>保存原因<\/button>/);
  const noMatch=await render([row({region:'MISSING'})],api=>api.open(api.rows.value[0]),{record:selected});
  assert.doesNotMatch(noMatch,/批次异常原因|ROOM_A 已保存原因/);
});

test('the actual inline reason editor saves only its exact ID and retains the draft after a failed save',async t=>{
  const calls=[];let finish;
  const view=mounted(t,{saveReasons:changes=>{calls.push(changes);return new Promise(resolve=>{finish=resolve;});}});
  view.api.open(view.api.rows.value[0]);await nextTick();
  assert.equal(view.reasonProps.itemId,'reason-a');assert.equal(view.reasonProps.inline,true);
  assert.equal(view.reasonApi.editing.value.id,'reason-a');
  view.reasonApi.draft.value='已确认上游文件缺失，已联系源系统补发';
  assert.equal(view.api.dirty.value,true);assert.equal(view.events.at(-1),true);
  const failed=view.reasonApi.save();await view.reasonApi.save();
  assert.deepEqual(calls,[{'reason-a':'已确认上游文件缺失，已联系源系统补发'}]);
  finish(false);await failed;assert.match(view.reasonApi.error.value,/未保存/);
  assert.equal(view.reasonApi.draft.value,'已确认上游文件缺失，已联系源系统补发');assert.equal(view.api.dirty.value,true);
  const retry=view.reasonApi.save();finish(true);await retry;
  assert.equal(calls.length,2);assert.equal(view.api.dirty.value,false);assert.equal(view.events.at(-1),false);
});

test('dirty editors block row switching and collapse and survive removal of their source row',async t=>{
  const calls=[],view=mounted(t,{saveReasons:async changes=>{calls.push(changes);return true;}});
  view.api.open(view.api.rows.value[0]);await nextTick();
  const editor=view.reasonApi;editor.draft.value='原机房失败任务已联系上游处理';
  view.api.toggle(view.api.rows.value[0]);view.api.open(view.api.rows.value[1]);view.api.toggle(view.api.rows.value[1]);
  assert.equal(view.api.expanded.value.region,'ROOM_A');assert.equal(view.api.locked.value,true);
  view.props.rows=[row({region:'ROOM_B'})];
  view.props.record=record([reason({id:'reason-b',region:'ROOM_B'})],{revision:2,version:2});await nextTick();
  assert.deepEqual(view.api.visibleRows.value.map(value=>value.region),['ROOM_A','ROOM_B']);
  assert.equal(view.reasonApi,editor);assert.equal(editor.draft.value,'原机房失败任务已联系上游处理');
  assert.equal(editor.stale.value,true);assert.equal(editor.canSave.value,false);await editor.save();assert.deepEqual(calls,[]);
  assert.equal(view.events.at(-1),true);
  editor.close();await nextTick();assert.equal(view.api.dirty.value,false);
  assert.deepEqual(view.api.visibleRows.value.map(value=>value.region),['ROOM_B']);
});

test('a newer version blocks an old dirty reason even when the system-room pair still exists',async t=>{
  const calls=[],view=mounted(t,{saveReasons:async changes=>{calls.push(changes);return true;}});
  view.api.open(view.api.rows.value[0]);await nextTick();
  const editor=view.reasonApi;editor.draft.value='本地尚未保存的排查进展';
  view.props.record=record([reason({id:'reason-new',reason:'新采集版本的原因'})],{revision:2,version:2});await nextTick();
  assert.equal(view.reasonApi,editor);assert.equal(editor.stale.value,true);assert.equal(editor.canSave.value,false);
  assert.equal(editor.draft.value,'本地尚未保存的排查进展');await editor.save();assert.deepEqual(calls,[]);
  editor.close();await nextTick();
  assert.equal(view.reasonProps.itemId,'reason-new');
  assert.deepEqual(view.reasonApi.items.value.map(value=>value.reason),['新采集版本的原因']);
  assert.equal(view.api.dirty.value,false);
});

test('an unchanged read-only expansion uses the selected newer version reason instead of an obsolete ID',async t=>{
  const view=mounted(t,{editable:false,record:record([reason({reason:'旧版本原因'})])});
  view.api.open(view.api.rows.value[0]);await nextTick();
  assert.equal(view.reasonApi.editing.value,null);view.reasonApi.begin(view.reasonApi.items.value[0]);
  assert.equal(view.reasonApi.editing.value,null);
  view.props.rows=[row()];
  view.props.record=record([reason({id:'reason-new',reason:'新版本原因'})],{revision:2,version:2});await nextTick();
  assert.equal(view.reasonProps.itemId,'reason-new');
  assert.deepEqual(view.reasonApi.items.value.map(value=>value.reason),['新版本原因']);
  assert.equal(view.reasonApi.editing.value,null);
});

test('busy state blocks opening and saves, and unmount clears the parent dirty guard',async t=>{
  const calls=[],view=mounted(t,{busy:true,saveReasons:async changes=>{calls.push(changes);return true;}});
  view.api.open(view.api.rows.value[0]);assert.equal(view.api.expanded.value,null);
  view.props.busy=false;await nextTick();view.api.open(view.api.rows.value[0]);await nextTick();
  view.reasonApi.draft.value='失败批次已重新提交，等待执行结果';
  view.props.busy=true;await nextTick();await view.reasonApi.save();assert.deepEqual(calls,[]);
  view.unmount();assert.equal(view.events.at(-1),false);
});

test('search, system and issue-only filters change visible rows without altering whole-snapshot totals',async()=>{
  const input=[row({system:'ACT',region:'DB',job_remains:386}),row({system:'AUTH',region:'DB',job_remains:114}),
    row({system:'DASP',region:'NFX',job_remains:79}),row({system:'DASP',region:'DB',job_remains:116,is_abnormal:false,abnormal_detail:''}),
    row({system:'DASP',region:'HF',job_remains:80,is_abnormal:false,abnormal_detail:''})];
  for (const [configure,expected] of [[()=>{},5],[api=>{api.query.value='dasp';},3],[api=>{api.system.value='DASP';},3],
    [api=>{api.onlyIssues.value=true;},3],[api=>{api.system.value='DASP';api.onlyIssues.value=true;},1],
    [api=>{api.query.value='missing';},0]]) {
    const html=await render(input,api=>{configure(api);assert.equal(api.batch.value.remaining,775);assert.equal(api.batch.value.groupCount,5);});
    assert.equal(mainRows(html).length,expected);assert.match(html,/3 个系统 · 5 组机房 · 异常 <strong>3 组/);
    if (!expected) assert.match(html,/没有符合筛选条件的系统 \/ 机房/);
  }
});
