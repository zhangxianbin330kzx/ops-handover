import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {compileScript, parse} from '@vue/compiler-sfc';
import {createRenderer, h, nextTick, shallowReactive} from 'vue';
import {renderToString} from 'vue/server-renderer';

const file = new URL('../src/components/ExceptionReasons.vue',import.meta.url);
const {descriptor} = parse(readFileSync(file,'utf8'));
async function load(inlineTemplate) {
  const code = compileScript(descriptor,{id:'exception-reasons',inlineTemplate}).content
    .replace(/from ['"]vue['"]/g,'from '+JSON.stringify(import.meta.resolve('vue')))
    .replace("'../domain/reason-validation.js'",JSON.stringify(new URL('../src/domain/reason-validation.js',import.meta.url).href));
  return (await import('data:text/javascript;base64,'+Buffer.from(code).toString('base64'))).default;
}
const [withTemplate,withSetup] = await Promise.all([load(true),load(false)]);
const sample = () => ({id:'record-a',revision:1,version:4,exception_items:[
  {id:'i-1',group:'inspection',title:'检查一',reason:'升级失败'},
  {id:'i-2',group:'inspection',title:'检查二',reason:''},
  {id:'a-1',group:'alerts',title:'告警一',reason:''},
]});

function mounted(t, saveReasons, editable = true, overrides = {}, input) {
  const props=shallowReactive({record:sample(),group:'inspection',busy:false,editable,saveReasons,...overrides});
  const events=[]; let api;
  const Component={...withSetup,setup(props,ctx) {api=withSetup.setup(props,ctx);if(input)api.input=input;return ()=>null;}};
  const renderer=createRenderer({
    createComment:()=>({}),createText:()=>({}),createElement:()=>({}),insert:()=>{},remove:()=>{},
    setText:()=>{},setElementText:()=>{},patchProp:()=>{},parentNode:()=>null,nextSibling:()=>null,
  });
  const Wrapper={setup:()=>()=>h(Component,{...props,onDirty:value=>events.push(value)})};
  const root={}; renderer.render(h(Wrapper),root);
  const unmount=()=>renderer.render(null,root); t.after(unmount);
  return {api,props,events,unmount};
}

test('the module shows its pending entries first, and history renders the saved reasons without edit controls',async()=>{
  const props={record:sample(),group:'inspection',saveReasons:async()=>true};
  let html=await renderToString(h(withTemplate,{...props,editable:false}));
  assert.ok(html.indexOf('检查二')<html.indexOf('检查一'));
  assert.match(html,/已说明 1 \/ 2 项/); assert.match(html,/升级失败/);
  assert.doesNotMatch(html,/项待填|告警一|<button|<textarea/);
  html=await renderToString(h(withTemplate,{...props,editable:true}));
  assert.match(html,/1 项待填/); assert.match(html,/<button [^>]*class="button primary small"[^>]*>填写<\/button>/); assert.match(html,/<button [^>]*class="text-button"[^>]*>修改<\/button>/);
});

test('legacy snapshots and groups without required items do not acquire a reason block',async()=>{
  for(const record of [{id:'old',snapshot:{raw:{inspection:[{rule_name:'old item'}]}}},sample()]) {
    const group=record.id==='old'?'inspection':'batch';
    const html=await renderToString(h(withTemplate,{record,group,editable:true,saveReasons:async()=>true}));
    assert.doesNotMatch(html,/异常原因|未填写|已填齐|<section/);
  }
});

test('the report and archive summary is collapsed, names each group, and shows only its own version of the text',async()=>{
  const record=sample();
  const previous={...record,revision:0,exception_items:[{...record.exception_items[0],reason:'上一版原因'}]};
  const current=await renderToString(h(withTemplate,{record}));
  assert.match(current,/<details\b/); assert.doesNotMatch(current,/<details[^>]*\sopen|<button|<textarea/);
  assert.match(current,/已说明 1 \/ 3 项/); assert.match(current,/升级失败/);
  assert.match(current,/巡检 · /); assert.match(current,/告警 · /); assert.match(current,/未记录原因/);
  const archive=await renderToString(h(withTemplate,{record:previous}));
  assert.match(archive,/已说明 1 \/ 1 项/); assert.match(archive,/上一版原因/);
  assert.doesNotMatch(archive,/升级失败|检查二|告警一/);
});

test('a failed save retains the draft and the dirty guard until a successful retry',async t=>{
  const calls=[];let finish;
  const v=mounted(t,changes=>{calls.push(changes);return new Promise(resolve=>{finish=resolve;});});
  const {api,props}=v;
  api.begin(props.record.exception_items[1]);api.draft.value='  连接中断  ';
  assert.equal(v.events.at(-1),true);
  api.begin(props.record.exception_items[0]);assert.equal(api.editing.value.id,'i-2');
  const failed=api.save();await api.save();assert.deepEqual(calls,[{'i-2':'连接中断'}]);
  finish(false);await failed;assert.equal(api.draft.value,'  连接中断  ');
  assert.match(api.error.value,/未保存/);assert.equal(api.canSave.value,true);
  const retry=api.save();finish(true);await retry;
  assert.equal(api.editing.value,null);assert.equal(v.events.at(-1),false);
});

test('reason editing explains explicit filler and retains the draft without saving',async t=>{
  const calls=[];
  const v=mounted(t,async changes=>{calls.push(changes);return true;});
  v.api.begin(v.props.record.exception_items[1]);
  v.api.draft.value='  待查  ';
  assert.equal(v.api.canSave.value,false);
  assert.match(v.api.validationError.value,/排查进展/);
  await v.api.save();
  assert.deepEqual(calls,[]);
  assert.equal(v.api.draft.value,'  待查  ');
  v.api.draft.value='根因待查，已导出日志交网络组排查';
  await v.api.save();
  assert.equal(calls.length,1);
  assert.equal(v.api.editing.value,null);
});

for (const group of ['inspection','alerts','batch']) test(group+' template inserts only into an empty editable draft and remains unsaved',async t=>{
  const calls=[];const {api,props,events}=mounted(t,async changes=>{calls.push(changes);return true;});
  const item={id:'template-item',group,title:'本模块事项',reason:''};
  props.group=group;props.record={...props.record,exception_items:[item]};
  await nextTick();
  api.begin(item);
  assert.equal(api.canInsertTemplate.value,true);
  api.insertTemplate();
  assert.match(api.draft.value,/【请填写：/);
  assert.match(api.validationError.value,/占位符/);
  assert.equal(api.canSave.value,false);
  assert.equal(events.at(-1),true);
  await api.save();assert.deepEqual(calls,[]);
  api.draft.value='原有说明，等待上游文件';api.insertTemplate();
  assert.equal(api.draft.value,'原有说明，等待上游文件');
  api.draft.value='';props.busy=true;await nextTick();api.insertTemplate();assert.equal(api.draft.value,'');
  props.busy=false;props.editable=false;await nextTick();api.insertTemplate();assert.equal(api.draft.value,'');
  props.editable=true;props.record={...props.record,revision:2};await nextTick();api.insertTemplate();assert.equal(api.draft.value,'');
});

test('a specific server rejection is shown next to the unchanged draft',async t=>{
  const {api,props}=mounted(t,async()=>{throw new Error('服务端拒绝：请补充具体排查对象');});
  api.begin(props.record.exception_items[1]);api.draft.value='上游连接中断';
  await api.save();
  assert.match(api.error.value,/服务端拒绝：请补充具体排查对象/);
  assert.equal(api.draft.value,'上游连接中断');
  assert.notEqual(api.editing.value,null);
});

test('editable legacy filler is listed once for correction and historical text stays unclassified',async t=>{
  const {api,props}=mounted(t,async()=>true);
  const item={id:'old',group:'inspection',title:'旧说明',reason:'已处理'};
  props.record={...props.record,phase:'DRAFT',exception_items:[item]};
  await nextTick();
  assert.equal(api.missing.value.length,1);
  assert.equal(api.rows.value.length,1);
  props.editable=false;
  await nextTick();
  assert.equal(api.missing.value.length,0);
  assert.equal(api.rows.value[0].reason,'已处理');
});

test('a concurrent revision keeps the original draft accessible but cannot overwrite any new reason',async t=>{
  const calls=[];const {api,props,events}=mounted(t,async changes=>{calls.push(changes);return true;});
  const [original]=props.record.exception_items;api.begin(original);api.draft.value='我的说明';
  props.record={...props.record,version:5,revision:2,exception_items:[]};await nextTick();
  assert.equal(api.stale.value,true);assert.equal(api.rows.value[0].id,original.id);
  assert.equal(api.draft.value,'我的说明');await api.save();assert.deepEqual(calls,[]);
  api.close();assert.equal(api.rows.value.length,0);assert.equal(events.at(-1),false);
});

test('reason limits count Unicode code points; clearing an existing reason saves an empty reason',async t=>{
  const calls=[];const {api,props}=mounted(t,async changes=>{calls.push(changes);return true;});
  api.begin(props.record.exception_items[0]);
  api.draft.value='𠮷'.repeat(2000);assert.equal(api.canSave.value,true);
  api.draft.value+='末';assert.equal(api.canSave.value,false);await api.save();assert.deepEqual(calls,[]);
  api.draft.value='   ';await api.save();assert.deepEqual(calls,[{'i-1':''}]);
});

test('history cannot start an edit and unmount removes the guard after a rejected request',async t=>{
  const {api,props,events,unmount}=mounted(t,async()=>{throw new Error('connect failed');},false);
  api.begin(props.record.exception_items[0]);assert.equal(api.editing.value,null);
  props.editable=true;await nextTick();api.begin(props.record.exception_items[0]);
  api.draft.value='保留此文本';await api.save();assert.equal(api.draft.value,'保留此文本');
  assert.match(api.error.value,/未保存/);assert.equal(events.at(-1),true);
  unmount();assert.equal(events.at(-1),false);
});

const batchRecord = () => ({...sample(),exception_items:[...sample().exception_items,
  {id:'batch-1',group:'batch',title:'SYS · 机房A',reason:''},
  {id:'batch-10',group:'batch',title:'SYS · 机房B',reason:'上游文件未到'},
]});

test('itemId filters the exact item within the requested group',async t=>{
  const {api,props}=mounted(t,async()=>true,true,{record:batchRecord(),group:'batch',itemId:'batch-1'});
  assert.deepEqual(api.items.value.map(item=>item.id),['batch-1']);
  props.itemId='batch-';await nextTick();assert.deepEqual(api.items.value,[]);
  props.itemId='i-1';await nextTick();assert.deepEqual(api.items.value,[]);
  props.itemId='';await nextTick();assert.deepEqual(api.items.value,[]);
});

test('inline rendering omits group counts and repeated item titles while retaining the saved reason and edit entry',async()=>{
  const html=await renderToString(h(withTemplate,{record:batchRecord(),group:'batch',itemId:'batch-10',inline:true,editable:true,saveReasons:async()=>true}));
  assert.match(html,/class="exception-reasons inline-reason"/);
  assert.match(html,/<strong>批次异常原因<\/strong>/);
  assert.match(html,/上游文件未到/);assert.match(html,/>修改<\/button>/);
  assert.doesNotMatch(html,/section-heading|已说明|项待填|SYS · 机房|检查一|告警一/);
});

test('an editable inline item starts editing on mount without focus and cancellation does not reopen it',async t=>{
  let focuses=0;const input={focus:()=>{focuses++;}};
  const {api,events}=mounted(t,async()=>true,true,{record:batchRecord(),group:'batch',itemId:'batch-1',inline:true},input);
  await nextTick();
  assert.equal(api.editing.value.id,'batch-1');assert.equal(api.draft.value,'');
  assert.equal(api.dirty.value,false);assert.equal(focuses,0);
  api.draft.value='等待上游文件';assert.equal(events.at(-1),true);
  api.close();await nextTick();
  assert.equal(api.editing.value,null);assert.equal(events.at(-1),false);assert.equal(focuses,0);
  api.begin(api.items.value[0]);await nextTick();assert.equal(focuses,1);
});

test('inline mount respects readonly, busy and unique-item requirements',async t=>{
  for(const overrides of [{editable:false},{busy:true},{itemId:undefined},{itemId:'missing'}]) {
    const {api}=mounted(t,async()=>true,true,{record:batchRecord(),group:'batch',itemId:'batch-1',inline:true,...overrides});
    await nextTick();assert.equal(api.editing.value,null);
  }
});

test('inline editing reuses templates, Unicode limits, save failure recovery and the saved display state',async t=>{
  const calls=[];let accept=false;let view;
  view=mounted(t,async changes=>{
    calls.push(changes);
    if(!accept)return false;
    view.props.record={...view.props.record,revision:2,exception_items:view.props.record.exception_items.map(item=>
      item.id==='batch-1'?{...item,reason:changes[item.id]}:item)};
    return true;
  },true,{record:batchRecord(),group:'batch',itemId:'batch-1',inline:true});
  const {api,events}=view;
  api.insertTemplate();assert.match(api.draft.value,/【请填写：/);assert.equal(api.canSave.value,false);
  api.draft.value='𠮷'.repeat(2001);assert.equal(api.canSave.value,false);
  api.draft.value='  等待上游文件，已联系源系统补发  ';
  await api.save();assert.equal(api.editing.value.id,'batch-1');assert.match(api.error.value,/未保存/);
  assert.equal(api.draft.value,'  等待上游文件，已联系源系统补发  ');assert.equal(events.at(-1),true);
  accept=true;await api.save();await nextTick();
  assert.deepEqual(calls,[{'batch-1':'等待上游文件，已联系源系统补发'},{'batch-1':'等待上游文件，已联系源系统补发'}]);
  assert.equal(api.editing.value,null);assert.equal(events.at(-1),false);
  assert.equal(api.items.value[0].reason,'等待上游文件，已联系源系统补发');
  const html=await renderToString(h(withTemplate,{...view.props}));
  assert.match(html,/等待上游文件，已联系源系统补发/);assert.match(html,/>修改<\/button>/);
  assert.doesNotMatch(html,/section-heading|SYS · 机房/);
});

test('an inline draft survives a new revision or removed target and cannot overwrite its replacement',async t=>{
  const calls=[];
  const {api,props,events}=mounted(t,async changes=>{calls.push(changes);return true;},true,
    {record:batchRecord(),group:'batch',itemId:'batch-1',inline:true});
  api.draft.value='旧版本输入，等待上游文件';
  props.record={...props.record,revision:2,exception_items:props.record.exception_items.map(item=>
    item.id==='batch-1'?{...item,reason:'新版本已补发文件'}:item)};
  await nextTick();
  assert.equal(api.stale.value,true);assert.equal(api.canSave.value,false);assert.equal(api.canInsertTemplate.value,false);
  await api.save();assert.deepEqual(calls,[]);assert.equal(api.draft.value,'旧版本输入，等待上游文件');
  props.record={...props.record,revision:3,exception_items:props.record.exception_items.filter(item=>item.id!=='batch-1')};
  await nextTick();
  assert.deepEqual(api.rows.value.map(item=>item.id),['batch-1']);
  assert.equal(api.draft.value,'旧版本输入，等待上游文件');assert.equal(events.at(-1),true);
  api.close();await nextTick();assert.deepEqual(api.rows.value,[]);assert.equal(events.at(-1),false);
});
