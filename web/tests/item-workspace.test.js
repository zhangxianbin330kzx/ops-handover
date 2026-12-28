import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {compileScript, parse} from '@vue/compiler-sfc';
import {createRenderer, h, nextTick, ref, shallowReactive, toRef} from 'vue';
import D from '../src/domain/ops-data.js';
import {useModuleReview} from '../src/composables/useModuleReview.js';

// Exercise the actual SFC setup with Vue's scheduler and component lifecycle.
// A null render avoids introducing a browser DOM dependency into these tests.
const componentUrl = new URL('../src/components/ItemWorkspace.vue', import.meta.url);
const {descriptor} = parse(readFileSync(componentUrl, 'utf8'));
const compiled = compileScript(descriptor, {id:'item-workspace-test'}).content.replace(/^import (AppModal|ChangeDetailsTable|ChangeSystemBoard|WorkspaceDetail) from .*;$/gm, 'const $1 = {};').replace(/from ['"]([^'"]+)['"]/g, (_match, specifier) => {
  const url = specifier.startsWith('.') ? new URL(specifier, componentUrl).href : import.meta.resolve(specifier);
  return 'from ' + JSON.stringify(url);
});
const {default:ItemWorkspace} = await import('data:text/javascript;base64,' + Buffer.from(compiled+'\n//# sourceURL=ItemWorkspace.test-setup.js').toString('base64'));
const settle = async () => { await nextTick(); await new Promise(resolve => setImmediate(resolve)); };
const keys = ['inspection','alerts','changes','todos'];
function savedRecord() {
  return {id:'test',revision:1,version:1,round:1,handover:'evening',phase:'PENDING_CONFIRM',notes:{},checks:{},brief_item_ids:[],
    snapshot:{runtime_mode:'demo',fetched_at:'2026-10-30T09:00:00+08:00',requests:keys.map(key=>({key,status:'ok',source:'sample'}))},
    summary:{groups:Object.fromEntries(keys.map(key=>[key,{total:30,checked:0,request_status:'ok'}]))}};
}
function items(group='inspection', page=1) {
  return {items:[{id:group+'-'+page,key:group,reference:'example',title:'Example item',detail:'Complete detail',raw:{log:'Complete raw log'},note:'',checked:false}],total:30,facets:{}};
}
const response = data => ({ok:true,status:200,text:async()=>JSON.stringify(data)});

function state(t, {handler, moduleReview=false}={}) {
  const props = shallowReactive({record:savedRecord(),group:'inspection',mode:'check',editable:true,busy:false,moduleReview:true});
  const calls = [], events = [], checks = [], bulkActions = [], moduleBulkActions = [];
  t.mock.method(globalThis,'fetch',async url=>{
    const params = new URL(url,'http://test/').searchParams;
    const call = {group:params.get('group'),page:Number(params.get('page')),system:params.get('system')};
    calls.push(call);
    return handler ? handler(call,calls) : response(items(call.group,call.page));
  });
  let api, review;
  const Component = {...ItemWorkspace,setup(componentProps,context) {
    api=ItemWorkspace.setup(componentProps,context);
    return ()=>null;
  }};
  const renderer = createRenderer({
    createComment:()=>({}),createText:()=>({}),createElement:()=>({}),
    insert:()=>{},remove:()=>{},setText:()=>{},setElementText:()=>{},patchProp:()=>{},
    parentNode:()=>null,nextSibling:()=>null,
  });
  const Wrapper = {setup() {
    if(moduleReview)review=useModuleReview(toRef(props,'record'),{busy:toRef(props,'busy'),readOnly:ref(false),dirty:ref(false)});
    return ()=>h(Component,{...props,group:review?review.activeKey.value:props.group,onDirty:value=>events.push(value),onCheck:(...args)=>checks.push(args),onBulk:(...args)=>bulkActions.push(args),onBulkModule:(...args)=>moduleBulkActions.push(args)});
  }};
  const root = {};
  renderer.render(h(Wrapper),root);
  const unmount=()=>renderer.render(null,root);
  t.after(unmount);
  return {api,props,calls,events,checks,bulkActions,moduleBulkActions,unmount,get review(){return review;}};
}

test('switching modules coalesces reset watchers into one final page read',async t=>{
  const view=state(t);await settle();
  assert.equal(view.calls.length,1);
  view.calls.length=0;
  view.props.group='alerts';await settle();
  assert.deepEqual(view.calls,[{group:'alerts',page:1,system:''}]);
});

test('a completed module automatically advances without reading the old module or duplicating the next',async t=>{
  const view=state(t,{moduleReview:true});await settle();view.calls.length=0;
  const previous=view.props.record;
  view.props.record={...previous,version:2,summary:{groups:{...previous.summary.groups,inspection:{total:30,checked:30,request_status:'ok'}}}};
  await settle();
  assert.equal(view.review.activeKey.value,'alerts');
  assert.deepEqual(view.calls,[{group:'alerts',page:1,system:''}]);
});

test('clearing filters resets the page once, while a saved check retains the current page',async t=>{
  const view=state(t);await settle();
  view.api.page.value=2;await settle();view.calls.length=0;
  view.props.record={...view.props.record,version:2,checks:{'inspection-2':true}};await settle();
  assert.deepEqual(view.calls,[{group:'inspection',page:2,system:''}]);
  view.api.filters.system='example';await settle();
  view.api.page.value=2;await settle();view.calls.length=0;
  view.api.filters.q='previous search';await nextTick();
  view.api.clearFilters();await settle();
  await new Promise(resolve=>setTimeout(resolve,300));
  assert.deepEqual(view.calls,[{group:'inspection',page:1,system:''}]);
});

test('a module reset cancels both the old search debounce and the reset search debounce',async t=>{
  const view=state(t);await settle();view.calls.length=0;
  view.api.filters.q='previous search';await nextTick();
  view.props.group='alerts';await settle();
  await new Promise(resolve=>setTimeout(resolve,300));
  assert.deepEqual(view.calls,[{group:'alerts',page:1,system:''}]);
});

test('out-of-order responses cannot replace the selected module and unmounted requests cannot update state',async t=>{
  const pending=[];
  const view=state(t,{handler:call=>new Promise(resolve=>pending.push({call,resolve}))});
  await settle();
  view.props.group='alerts';await settle();
  pending[1].resolve(response(items('alerts')));await settle();
  pending[0].resolve(response(items('inspection')));await settle();
  assert.equal(view.api.rows.value[0].key,'alerts');
  view.api.refresh();await settle();view.unmount();
  pending[2].resolve(response(items('todos')));await settle();
  assert.equal(view.api.rows.value[0].key,'alerts');
});

test('a queued read is cancelled on unmount before it starts',async t=>{
  const view=state(t);
  view.unmount();await settle();
  assert.equal(view.calls.length,0);
});

test('refreshes preserve a locally edited note and update only its saved baseline',async t=>{
  let note='original';
  const view=state(t,{handler:call=>response({...items(call.group,call.page),items:[{...items(call.group,call.page).items[0],note}]})});
  await settle();
  view.api.openDetail(view.api.rows.value[0]);
  view.api.activeDraft.value.value='unsaved local note';
  note='saved elsewhere';
  view.props.record={...view.props.record,version:2,notes:{'inspection-1':note}};
  await settle();
  assert.equal(view.api.activeDraft.value.value,'unsaved local note');
  assert.equal(view.api.activeDraft.value.saved,'saved elsewhere');
  assert.equal(view.api.dirty.value,true);
});

test('inline details toggle without changing the page or filters and retain unsaved notes',async t=>{
  const view=state(t,{handler:call=>response({...items(call.group,call.page),items:[
    {...items(call.group,call.page).items[0],id:'first'},
    {...items(call.group,call.page).items[0],id:'second'},
  ]})});
  await settle();view.api.page.value=2;view.api.filters.system='SYS';await settle();
  view.api.page.value=2;await settle();view.calls.length=0;
  view.api.openDetail(view.api.rows.value[0]);
  view.api.activeDraft.value.value='retain this draft';
  view.api.toggleDetail(view.api.rows.value[1]);
  assert.equal(view.api.detail.value.item.id,'second');
  view.api.toggleDetail(view.api.rows.value[0]);
  assert.equal(view.api.activeDraft.value.value,'retain this draft');
  view.api.toggleDetail(view.api.rows.value[0]);await settle();
  assert.equal(view.api.detail.value,null);
  assert.equal(view.api.page.value,2);
  assert.equal(view.api.filters.system,'SYS');
  assert.equal(view.api.changedDrafts.value.length,1);
  assert.equal(view.calls.length,0);
});

test('change group and execution filters reset pagination and clear selection',async t=>{
  const view=state(t);await settle();view.props.group='changes';await settle();
  view.api.page.value=2;await settle();view.api.selectPage(true);
  view.api.filters.changeGroup='todoCountList';view.api.filters.executionMode='AUTO';await settle();
  const params=new URL(globalThis.fetch.mock.calls.at(-1).arguments[0],'http://test/').searchParams;
  assert.equal(params.get('change_group'),'todoCountList');
  assert.equal(params.get('execution_mode'),'AUTO');
  assert.equal(view.api.page.value,1);
  assert.deepEqual(view.api.selectedIds.value,[]);
  view.props.group='inspection';await settle();
  assert.equal(view.api.filters.changeGroup,'');
  assert.equal(view.api.filters.executionMode,'');
});

test('table summaries are cached during selection and note editing, with full detail retained',async t=>{
  const short=t.mock.method(D,'shortText',D.shortText);
  const view=state(t);await settle();
  const rows=view.api.rows.value, count=short.mock.callCount();
  view.api.selectRow(rows[0].id,true);
  view.api.openDetail(rows[0]);
  view.api.activeDraft.value.value='draft';await settle();
  assert.equal(view.api.rows.value,rows);
  assert.equal(short.mock.callCount(),count);
  assert.equal(view.api.detail.value.item.detail,'Complete detail');
});

test('saved checks preserve bulk selection in the current page',async t=>{
  const view=state(t);await settle();
  view.api.selectPage(true);
  assert.deepEqual(view.api.selectedIds.value,['inspection-1']);
  view.props.record={...view.props.record,version:2};
  await settle();
  assert.deepEqual(view.api.selectedIds.value,['inspection-1']);
});

test('one selected action checks ordinary rows and inspection anomalies without a second row action',async t=>{
  const view=state(t,{handler:call=>response({...items(call.group,call.page),items:[
    {...items(call.group,call.page).items[0],id:'one'},
    {...items(call.group,call.page).items[0],id:'two',checked:true},
    {...items(call.group,call.page).items[0],id:'anomaly',bad:true},
  ]})});
  await settle();
  view.api.selectPage(true);
  view.api.bulk(true);
  assert.deepEqual(view.bulkActions,[[['one','anomaly'],true]]);
  assert.deepEqual(view.checks,[]);
  assert.deepEqual(view.api.selectedIds.value,['one','two','anomaly']);
  view.api.bulk(false);
  assert.deepEqual(view.bulkActions[1],[['two'],false]);
});

test('selection alone never saves checks and bulk actions wait while busy or read-only',async t=>{
  const view=state(t,{handler:call=>response({...items(call.group,call.page),items:[
    {...items(call.group,call.page).items[0],id:'anomaly',bad:true},
  ]})});
  await settle();
  view.api.selectPage(true);
  assert.deepEqual(view.checks,[]);
  assert.deepEqual(view.bulkActions,[]);
  assert.equal(view.api.rows.value[0].checked,false);
  view.props.busy=true;await settle();
  view.api.bulk(true);
  assert.deepEqual(view.bulkActions,[]);
  view.props.busy=false;view.props.editable=false;await settle();
  view.api.bulk(true);
  assert.deepEqual(view.bulkActions,[]);
  view.props.editable=true;await settle();
  view.api.bulk(true);
  assert.deepEqual(view.bulkActions,[[['anomaly'],true]]);
});

test('module bulk review confirms the unfiltered module count while retaining page selection',async t=>{
  const view=state(t);await settle();
  view.api.filters.system='example';await settle();
  view.api.page.value=2;await settle();
  view.api.selectPage(true);
  view.api.openDetail(view.api.rows.value[0]);
  view.api.confirmModuleBulk();
  view.api.prepareModuleBulk();
  assert.deepEqual(view.api.moduleBulkReview.value,{id:'test',version:1,group:'inspection',count:30});
  assert.deepEqual(view.moduleBulkActions,[]);
  view.api.escapeDetail({preventDefault:()=>assert.fail('modal owns Escape')});
  assert.equal(view.api.detail.value.item.id,'inspection-2');
  view.api.moduleBulkReview.value=null;
  view.api.confirmModuleBulk();
  assert.deepEqual(view.moduleBulkActions,[]);
  view.api.prepareModuleBulk();
  view.api.confirmModuleBulk();
  assert.deepEqual(view.moduleBulkActions,[['inspection',30]]);
  assert.deepEqual(view.api.selectedIds.value,['inspection-2']);
  assert.equal(view.api.page.value,2);
  assert.equal(view.api.filters.system,'example');
});

test('module bulk review rejects stale scope, unavailable collection, and a read-only view',async t=>{
  const view=state(t);await settle();
  view.api.prepareModuleBulk();
  view.props.record={...view.props.record,version:2};
  await settle();
  assert.equal(view.api.moduleBulkStale.value,true);
  view.api.confirmModuleBulk();
  assert.deepEqual(view.moduleBulkActions,[]);
  view.api.moduleBulkReview.value=null;
  const record=view.props.record;
  view.props.editable=false;
  await settle();
  view.api.prepareModuleBulk();
  assert.equal(view.api.moduleBulkReview.value,null);
  view.props.editable=true;
  view.props.record={...record,snapshot:{...record.snapshot,requests:record.snapshot.requests.map(source=>
    source.key==='inspection'?{...source,status:'error'}:source)},collection_exceptions:{inspection:'接口超时，接班后检查'}};
  await settle();
  view.api.prepareModuleBulk();
  assert.equal(view.api.moduleBulkCount.value,0);
  assert.equal(view.api.moduleBulkReview.value,null);
});

test('raw JSON is generated only when expanded and retains the full original log',async t=>{
  let reads=0;
  const log='完整原始日志😀'.repeat(2000);
  const raw={log};
  const view=state(t,{handler:call=>response({...items(call.group,call.page),items:[{...items(call.group,call.page).items[0],raw}]})});
  await settle();
  // Observe UI serialization after the HTTP JSON body has been decoded.
  Object.defineProperty(view.api.rows.value[0].raw,'log',{get(){reads+=1;return log;}});
  view.api.openDetail(view.api.rows.value[0]);
  assert.equal(view.api.rawDetail.value,'');assert.equal(reads,0);
  view.api.rawExpanded.value=true;
  assert.deepEqual(JSON.parse(view.api.rawDetail.value),{log});assert.equal(reads,1);
  view.api.activeDraft.value.value='draft';await settle();
  assert.deepEqual(JSON.parse(view.api.rawDetail.value),{log});assert.equal(reads,1);
  view.api.openDetail(view.api.rows.value[0]);
  assert.equal(view.api.rawExpanded.value,false);
  assert.equal(view.api.rawDetail.value,'');assert.equal(reads,1);
});


test('notice, delivery and phase updates do not reload unchanged detail data',async t=>{
  const view=state(t);await settle();view.calls.length=0;
  view.props.record={...structuredClone(view.props.record),version:2,notice:'saved notice',phase:'CONFIRMED',deliveries:{notice:{status:'success'}}};
  await settle();
  assert.equal(view.calls.length,0);
  view.props.record={...view.props.record,version:3,checks:{'inspection-1':true}};
  await settle();assert.equal(view.calls.length,1);
  view.props.record={...structuredClone(view.props.record),version:4};
  await settle();assert.equal(view.calls.length,1);
  view.props.record={...view.props.record,version:5,checks:{'inspection-1':false},notes:{'inspection-1':'saved note'}};
  await settle();assert.equal(view.calls.length,2);
});

test('a check that removes the final filtered page moves to the new last page',async t=>{
  let remaining=30;
  const view=state(t,{handler:call=>response({...items(call.group,call.page),total:remaining})});
  await settle();view.api.filters.checkState='unchecked';await settle();
  view.api.page.value=2;await settle();view.calls.length=0;
  remaining=20;
  view.props.record={...view.props.record,version:2,checks:{'inspection-2':true}};
  await settle();await settle();
  assert.deepEqual(view.calls.map(call=>call.page),[2,1]);
  assert.equal(view.api.page.value,1);
  assert.equal(view.api.total.value,20);
  assert.equal(view.api.loading.value,false);
});


test('an asynchronous save waits for busy to clear before reading the next completed-module destination',async t=>{
  const view=state(t,{moduleReview:true});await settle();view.calls.length=0;
  view.props.busy=true;await settle();
  const previous=view.props.record;
  view.props.record={...previous,version:2,checks:{'inspection-1':true},summary:{groups:{...previous.summary.groups,inspection:{total:30,checked:30,request_status:'ok'}}}};
  await settle();
  assert.equal(view.calls.length,0);
  assert.equal(view.api.loading.value,true);
  view.props.busy=false;await settle();
  assert.equal(view.review.activeKey.value,'alerts');
  assert.deepEqual(view.calls,[{group:'alerts',page:1,system:''}]);
  assert.equal(view.api.loading.value,false);
});
