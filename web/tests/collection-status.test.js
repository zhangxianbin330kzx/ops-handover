import {test} from 'node:test';
import assert from 'node:assert/strict';
import {effectScope, nextTick, ref} from 'vue';
import {useCollectionStatus} from '../src/composables/useCollectionStatus.js';
import {useHandover} from '../src/composables/useHandover.js';
const response=value=>({ok:true,status:200,text:async()=>JSON.stringify(value)});
const settle=()=>new Promise(resolve=>setImmediate(resolve));
const latest={available:true,cache_id:'cache-1',status:'ok',can_apply:true,fetched_at:'2026-11-09T08:15:00+08:00'};
function state(t,handler) {
  const record=ref({id:'first',version:5,is_current:true,checks:{a:true},exception_reasons:{b:'已保存原因'}}),busy=ref(false),active=ref(true);
  const timers=[],cleared=[],calls=[];
  t.mock.method(globalThis,'setInterval',(fn,ms)=>{timers.push({fn,ms});return timers.length;});
  t.mock.method(globalThis,'clearInterval',id=>cleared.push(id));
  t.mock.method(globalThis,'fetch',(url,init)=>{calls.push({url,method:init.method});return handler(url,init);});
  const effects=effectScope(),value=effects.run(()=>useCollectionStatus(record,busy,active));
  t.after(()=>effects.stop());
  return {...value,record,busy,active,timers,cleared,calls,effects};
}
test('polling reads only metadata and never replaces the saved handover',async t=>{
  const s=state(t,async()=>response(latest));
  const original=JSON.parse(JSON.stringify(s.record.value));
  await settle();
  assert.equal(s.timers[0].ms,30000);
  assert.deepEqual(s.status.value,latest);
  await s.timers[0].fn();
  assert.deepEqual(s.record.value,original);
  assert.deepEqual(s.calls,[{url:'api/handovers/first/collection',method:'GET'},{url:'api/handovers/first/collection',method:'GET'}]);
  s.busy.value=true;await s.timers[0].fn();assert.equal(s.calls.length,2);
  s.effects.stop();assert.deepEqual(s.cleared,[1]);
});
test('late response for another record or version and disposed reads are discarded',async t=>{
  const pending=[];
  const s=state(t,()=>new Promise(resolve=>pending.push(resolve)));
  s.record.value={...s.record.value,id:'second',version:6};await nextTick();
  pending[1](response({...latest,cache_id:'new'}));await settle();
  pending[0](response(latest));await settle();
  assert.equal(s.status.value.cache_id,'new');
  const read=s.refresh();s.effects.stop();pending[2](response({...latest,cache_id:'disposed'}));await read;
  assert.equal(s.status.value.cache_id,'new');
});
test('inactive and non-current records never poll; returning resumes checks',async t=>{
  const s=state(t,async()=>response(latest));await settle();
  s.active.value=false;await nextTick();await s.timers[0].fn();assert.equal(s.calls.length,1);
  assert.equal(s.status.value,null);
  s.record.value={...s.record.value,is_current:false,version:6};s.active.value=true;
  await nextTick();await s.timers[0].fn();assert.equal(s.calls.length,1);
  s.record.value={...s.record.value,is_current:true,version:7};await settle();assert.equal(s.calls.length,2);
});
test('failed refresh reports error without turning the previous reading into current success',async t=>{
  let fail=false;
  const s=state(t,async()=>{if(fail)throw new Error('offline');return response(latest);});await settle();
  fail=true;assert.equal(await s.refresh(),false);assert.match(s.error.value,/浏览器连接 OPS 接口失败/);
  assert.deepEqual(s.status.value,latest);assert.equal(s.loading.value,false);
});
function handoverState(t) {
  const previous=Object.getOwnPropertyDescriptor(globalThis,'window');
  Object.defineProperty(globalThis,'window',{configurable:true,value:{location:{hash:'#current'},history:{replaceState(){}}}});
  t.after(()=>{if(previous)Object.defineProperty(globalThis,'window',previous);else delete globalThis.window;});
  const s=useHandover();
  s.record.value={id:'first',version:5,is_current:true,handover_date:'2026-11-09',handover:'morning'};
  return s;
}
test('applying requires the reviewed record and version and sends the precise cache token once',async t=>{
  const s=handoverState(t),calls=[];
  t.mock.method(globalThis,'fetch',async(url,init)=>{calls.push({url,method:init.method,body:JSON.parse(init.body)});return response({...s.record.value,version:6});});
  assert.equal(await s.applyCollection({...latest,record_id:'first',record_version:4}),false);
  assert.equal(calls.length,0);
  assert.equal(await s.applyCollection({...latest,record_id:'first',record_version:5}),true);
  assert.deepEqual(calls,[{url:'api/handovers/first/apply-collection?compact=true',method:'POST',body:{expected_version:5,cache_id:'cache-1'}}]);
  assert.equal(s.record.value.version,6);
});
test('a cache conflict reloads the record without retrying the update',async t=>{
  const s=handoverState(t),calls=[];
  t.mock.method(globalThis,'fetch',async(url,init)=>{
    calls.push({url,method:init.method});
    if(init.method==='POST')return {ok:false,status:409,text:async()=>JSON.stringify({error:{code:'STALE_COLLECTION_CACHE',message:'已有更新的采集，请重新查看'}})};
    return response({...s.record.value,version:6});
  });
  assert.equal(await s.applyCollection({...latest,record_id:'first',record_version:5}),false);
  assert.deepEqual(calls.map(x=>x.method),['POST','GET']);
  assert.equal(s.record.value.version,6);assert.match(s.error.value,/重新查看/);
});
