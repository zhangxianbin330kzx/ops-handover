import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {compileScript, parse} from '@vue/compiler-sfc';
import {createRenderer, h, nextTick, shallowReactive} from 'vue';
import {useHandover} from '../src/composables/useHandover.js';

const options={today:'2026-10-30',default_handover:'evening',runtime_mode:'production',test_tools_enabled:false};
const row={id:'example-one',version:7,revision:1,round:1,handover_date:'2026-10-29',handover:'evening',phase_label:'待接班人核对确认',deleted_at:null,can_delete:true,delete_reason:null};
const second={...row,id:'example-two',version:12,handover_date:'2026-10-28',handover:'morning'};
const response=(value,status=200)=>({ok:status<400,status,text:async()=>JSON.stringify(value)});

function setup(t,{hash='#history',initial=[row,second],handler}={}) {
  const previous=Object.getOwnPropertyDescriptor(globalThis,'window');
  const location={hash};
  Object.defineProperty(globalThis,'window',{configurable:true,value:{location,history:{replaceState:(_state,_title,value)=>{location.hash=value;}}}});
  t.after(()=>{if(previous)Object.defineProperty(globalThis,'window',previous);else delete globalThis.window;});
  const calls=[];
  let firstList=true;
  t.mock.method(globalThis,'fetch',async(url,init)=>{
    const call={url,method:init.method,body:init.body?JSON.parse(init.body):undefined};calls.push(call);
    if(url==='api/options')return response(options);
    if(firstList && init.method==='GET' && url.startsWith('api/handovers')){firstList=false;return response(initial);}
    return handler(call,calls);
  });
  return {state:useHandover(),calls};
}

test('production history review is explicit, captures versions, and submits only the reviewed records',async t=>{
  const {state,calls}=setup(t,{handler:call=>{
    if(call.method==='GET')return response([]);
    assert.deepEqual(call,{url:'api/handovers/manage',method:'POST',body:{action:'trash',records:[{id:second.id,expected_version:12},{id:row.id,expected_version:7}]}});
    return response({action:'trash',affected_ids:[second.id,row.id]});
  }});
  assert.equal(await state.initialize(),true);
  assert.equal(state.options.value.test_tools_enabled,false);
  assert.equal(state.historyReview.value,null);
  assert.equal(calls.some(call=>call.method!=='GET'),false);
  assert.equal(state.prepareHistoryManagement([second.id,row.id]),true);
  assert.deepEqual(state.historyReview.value,{action:'trash',records:[second,row].map(item=>({id:item.id,expected_version:item.version,handover_date:item.handover_date,handover:item.handover,phase_label:item.phase_label}))});
  assert.equal(calls.some(call=>call.method!=='GET'),false);
  assert.equal(await state.manageHistory(),true);
  assert.deepEqual(state.history.value,[]);
  assert.equal(state.historyReview.value,null);
  assert.match(state.info.value,/可在回收站恢复/);
  assert.equal(calls.filter(call=>call.method==='POST').length,1);
});

test('trash bookmarks load the trash list and restoration never calls reminders or sends messages',async t=>{
  const trashed={...row,version:8,deleted_at:'2026-10-30T12:00:00+08:00',can_delete:false};
  const {state,calls}=setup(t,{hash:'#history/trash',initial:[trashed],handler:call=>{
    if(call.method==='GET'){assert.equal(call.url,'api/handovers?deleted=true');return response([]);}
    assert.deepEqual(call.body,{action:'restore',records:[{id:row.id,expected_version:8}]});
    return response({action:'restore',affected_ids:[row.id]});
  }});
  assert.equal(await state.initialize(),true);
  assert.equal(state.historyTrash.value,true);
  assert.equal(calls[1].url,'api/handovers?deleted=true');
  assert.equal(state.prepareHistoryManagement([row.id]),true);
  assert.equal(await state.manageHistory(),true);
  assert.match(state.info.value,/未自动恢复提醒，也未发送消息/);
  assert.equal(window.location.hash,'#history/trash');
  assert.equal(calls.filter(call=>call.method==='POST').length,1);
  assert.equal(calls.some(call=>/deliveries|reminder|current/.test(call.url)),false);
});

test('empty, duplicate, unavailable, excessive and protected selections do not create a review or write',async t=>{
  const blocked={...row,id:'protected',can_delete:false,delete_reason:'当天常规交接不可移入回收站'};
  const {state,calls}=setup(t,{initial:[row,blocked],handler:()=>{throw new Error('Unexpected request');}});
  await state.initialize();
  for(const selection of [[],[row.id,row.id],['missing'],['protected'],Array.from({length:101},(_,i)=>String(i))]) {
    assert.equal(state.prepareHistoryManagement(selection),false);
    assert.equal(state.historyReview.value,null);
  }
  assert.equal(await state.manageHistory(),false);
  assert.equal(calls.some(call=>call.method==='POST'),false);
});

test('cancellation clears the review and management cannot run from another page',async t=>{
  const {state,calls}=setup(t,{handler:()=>{throw new Error('Unexpected request');}});await state.initialize();
  state.prepareHistoryManagement([row.id]);state.cancelHistoryManagement();
  assert.equal(await state.manageHistory(),false);
  state.prepareHistoryManagement([row.id]);state.page.value='work';
  assert.equal(await state.manageHistory(),false);
  assert.equal(state.prepareHistoryManagement([row.id]),false);
  assert.equal(calls.some(call=>call.method==='POST'),false);
});

test('a changed list version invalidates the confirmation instead of silently rebasing it',async t=>{
  const {state,calls}=setup(t,{handler:()=>{throw new Error('Unexpected request');}});await state.initialize();
  state.prepareHistoryManagement([row.id]);
  state.history.value[0].version=8;
  assert.equal(state.historyReview.value.records[0].expected_version,7);
  assert.equal(await state.manageHistory(),false);
  assert.equal(state.historyReview.value,null);
  assert.match(state.error.value,/重新选择、确认/);
  assert.equal(calls.some(call=>call.method==='POST'),false);
});

test('switching list scope invalidates a prepared action before submission',async t=>{
  const {state,calls}=setup(t,{handler:()=>{throw new Error('Unexpected request');}});await state.initialize();
  state.prepareHistoryManagement([row.id]);state.historyTrash.value=true;
  assert.equal(await state.manageHistory(),false);
  assert.equal(calls.some(call=>call.method==='POST'),false);
});

test('a server conflict refreshes the list once and requires another explicit selection and confirmation',async t=>{
  let writes=0;
  const {state,calls}=setup(t,{handler:call=>{
    if(call.method==='GET')return response([{...row,version:8}]);
    writes+=1;
    return writes===1?response({error:{code:'STALE_RECORD',message:'记录版本已变化'}},409):response({action:'trash',affected_ids:[row.id]});
  }});await state.initialize();state.prepareHistoryManagement([row.id]);
  assert.equal(await state.manageHistory(),false);
  assert.equal(state.historyReview.value,null);
  assert.equal(state.history.value[0].version,8);
  assert.match(state.error.value,/版本已变化/);
  assert.equal(await state.manageHistory(),false);
  assert.equal(writes,1);
  state.prepareHistoryManagement([row.id]);await state.manageHistory();
  const bodies=calls.filter(call=>call.method==='POST').map(call=>call.body.records[0].expected_version);
  assert.deepEqual(bodies,[7,8]);
});

test('a lost management response reconciles the visible list without replaying the request',async t=>{
  const {state,calls}=setup(t,{handler:call=>{
    if(call.method==='POST')throw new Error('response lost after mutation');
    return response([]);
  }});await state.initialize();state.prepareHistoryManagement([row.id]);
  assert.equal(await state.manageHistory(),false);
  assert.deepEqual(state.history.value,[]);
  assert.equal(state.historyReview.value,null);
  assert.equal(state.historyStale.value,false);
  assert.equal(await state.manageHistory(),false);
  assert.equal(calls.filter(call=>call.method==='POST').length,1);
});

test('a successful mutation followed by a failed list read reports success separately and blocks stale review',async t=>{
  let offline=true;
  const {state,calls}=setup(t,{handler:call=>{
    if(call.method==='POST')return response({action:'trash',affected_ids:[row.id]});
    if(offline)throw new Error('offline');
    return response([]);
  }});await state.initialize();state.prepareHistoryManagement([row.id]);
  assert.equal(await state.manageHistory(),false);
  assert.match(state.error.value,/记录已移入回收站.*列表刷新失败/);
  assert.equal(state.historyStale.value,true);
  assert.equal(state.historyReview.value,null);
  assert.equal(state.prepareHistoryManagement([row.id]),false);
  offline=false;assert.equal(await state.loadHistory(),true);
  assert.equal(state.historyStale.value,false);
  assert.deepEqual(state.history.value,[]);
  assert.equal(calls.filter(call=>call.method==='POST').length,1);
});

test('failure to refresh after a rejected operation leaves the list visibly stale until an explicit refresh',async t=>{
  const {state,calls}=setup(t,{handler:call=>{
    if(call.method==='POST')return response({error:{message:'记录正在推送'}},409);
    throw new Error('offline');
  }});await state.initialize();state.prepareHistoryManagement([row.id]);
  assert.equal(await state.manageHistory(),false);
  assert.equal(state.historyStale.value,true);
  assert.equal(state.historyReview.value,null);
  assert.equal(state.prepareHistoryManagement([row.id]),false);
  assert.equal(calls.filter(call=>call.method==='POST').length,1);
});

test('busy management ignores double submission and cannot cancel an in-flight review',async t=>{
  let finish;
  const {state,calls}=setup(t,{handler:call=>call.method==='POST'?new Promise(resolve=>{finish=resolve;}):response([])});
  await state.initialize();state.prepareHistoryManagement([row.id]);
  const first=state.manageHistory();
  assert.equal(state.busy.value,true);
  assert.equal(await state.manageHistory(),false);
  state.cancelHistoryManagement();assert.notEqual(state.historyReview.value,null);
  finish(response({action:'trash',affected_ids:[row.id]}));
  assert.equal(await first,true);
  assert.equal(state.busy.value,false);
  assert.equal(calls.filter(call=>call.method==='POST').length,1);
});

const historyUrl=new URL('../src/components/HistoryView.vue',import.meta.url);
const {descriptor}=parse(readFileSync(historyUrl,'utf8'));
const historySource=compileScript(descriptor,{id:'history-view-test'}).content
  .replace(/import AppModal from ['"][^'"]+['"];?/, 'const AppModal = {};')
  .replace(/from ['"]([^'"]+)['"]/g,(_match,name)=>'from '+JSON.stringify(name.startsWith('.')?new URL(name,historyUrl).href:import.meta.resolve(name)));
const {default:HistoryView}=await import('data:text/javascript;base64,'+Buffer.from(historySource+'\n//# sourceURL=HistoryView.test-setup.js').toString('base64'));
function historyView(t,initial={}) {
  const props=shallowReactive({records:[row,{...second,can_delete:false}],busy:false,trash:false,stale:false,review:null,...initial});
  let api;
  const events=[];
  const Component={...HistoryView,setup(values,context){api=HistoryView.setup(values,context);return()=>null;}};
  const renderer=createRenderer({createComment:()=>({}),createText:()=>({}),createElement:()=>({}),insert:()=>{},remove:()=>{},setText:()=>{},setElementText:()=>{},patchProp:()=>{},parentNode:()=>null,nextSibling:()=>null});
  const root={};
  renderer.render(h({render:()=>h(Component,{...props,onPrepare:ids=>events.push(ids)})}),root);
  t.after(()=>renderer.render(null,root));
  return {props,api,events};
}

test('history selection starts empty and select-page includes only eligible rows after entering management',async t=>{
  const view=historyView(t);
  assert.equal(view.api.managing.value,false);
  assert.deepEqual(view.api.selectedIds.value,[]);
  view.api.prepare();assert.deepEqual(view.events,[]);
  view.api.toggleManagement();view.api.selectPage(true);view.api.prepare();
  assert.deepEqual(view.events,[[row.id]]);
  assert.equal(view.api.allSelected.value,true);
  view.api.toggleManagement();
  assert.equal(view.api.managing.value,false);
  assert.deepEqual(view.api.selectedIds.value,[]);
});

test('fresh list results clear selections instead of carrying confirmation to new versions',async t=>{
  const view=historyView(t);view.api.toggleManagement();view.api.selectPage(true);
  view.props.records=[{...row,version:99}];await nextTick();
  assert.deepEqual(view.api.selectedIds.value,[]);
  view.api.prepare();assert.deepEqual(view.events,[]);
  view.props.trash=true;view.props.records=[{...row,deleted_at:'2026-10-30T12:00:00+08:00',can_delete:false}];await nextTick();
  assert.equal(view.api.managing.value,false);
  view.api.toggleManagement();view.api.selectPage(true);view.api.prepare();
  assert.deepEqual(view.events,[[row.id]]);
});

test('busy and stale history views cannot submit a selected batch',async t=>{
  const view=historyView(t);view.api.toggleManagement();view.api.selectPage(true);
  view.props.busy=true;await nextTick();view.api.prepare();view.api.toggleManagement();
  assert.equal(view.api.managing.value,true);
  assert.deepEqual(view.events,[]);
  view.props.busy=false;view.props.stale=true;await nextTick();view.api.prepare();
  assert.deepEqual(view.events,[]);
});
