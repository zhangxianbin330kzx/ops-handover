import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {compileScript, parse} from '@vue/compiler-sfc';
import {createRenderer, h, nextTick} from 'vue';
import {useHandover} from '../src/composables/useHandover.js';
import BriefImage from '../src/domain/brief-image.js';

const response = value => ({ok:true,status:200,text:async()=>JSON.stringify(value)});
const delivered = task_id => ({task_id,status:'success',receipt:{status:'simulated',receipt_id:'local-'+task_id}});
const settle = async () => { await nextTick(); await new Promise(resolve=>setImmediate(resolve)); };
function snapshot(revision=1) {
  return {handover:'morning',handover_date:'2026-11-02',scenario:'sample',revision,runtime_mode:'demo',
    picks:{},manuals:[],brief_item_ids:[],snapshot:{runtime_mode:'demo',source:'sample',duty:null,
      fetched_at:'2026-11-02T08:00:00+08:00',raw:{inspection:[],alerts:[],todos:[]},items:[],
      requests:['inspection','alerts','todos','duty'].map(key=>({key,status:'ok',source:'sample'})),
    }};
}
function savedRecord() {
  return {...snapshot(),id:'image-record',version:1,round:0,phase:'DRAFT',checks:{},notes:{},
    people:{outgoing:{kind:'ok',name:'交班调度'},incoming:{kind:'ok',name:'接班调度'}},
    deliveries:{brief:null,notice:null},summary:{total:0,checked:0,annotated:0,groups:{}},
  };
}
function browser(t) {
  const previous=Object.getOwnPropertyDescriptor(globalThis,'window');
  Object.defineProperty(globalThis,'window',{configurable:true,value:{location:{hash:'#current'},
    history:{replaceState(){}},addEventListener(){},removeEventListener(){},
  }});
  t.after(()=>{if(previous)Object.defineProperty(globalThis,'window',previous);else delete globalThis.window;});
}
function state(t,handler) {
  browser(t);
  const calls=[];
  t.mock.method(globalThis,'fetch',(url,init)=>{
    const call={url,method:init.method,body:init.body?JSON.parse(init.body):undefined};
    calls.push(call);
    return handler?handler(call,calls):response(snapshot(Number(url.split('/').at(-1))));
  });
  const render=t.mock.method(BriefImage,'render',()=> 'data:image/png;base64,preview');
  const store=useHandover();store.record.value=savedRecord();
  return {store,calls,render};
}

test('concurrent previews share one immutable version read and one render',async t=>{
  let finish;
  const value=state(t,()=>new Promise(resolve=>{finish=resolve;}));
  const first=value.store.briefImage(),second=value.store.briefImage();
  assert.equal(first,second);
  assert.deepEqual(value.calls.map(call=>[call.method,call.url]),[['GET','api/handovers/image-record/versions/1']]);
  assert.equal(value.render.mock.callCount(),0);
  // The version endpoint deliberately has no live id/version/history fields.
  finish(response(snapshot()));
  assert.equal(await first,'data:image/png;base64,preview');
  assert.equal(await second,await value.store.briefImage());
  assert.equal(value.calls.length,1);
  assert.equal(value.render.mock.callCount(),1);
});

test('notice, checks, phase and live version changes reuse the same image; revision and record changes do not',async t=>{
  const value=state(t),first=await value.store.briefImage();
  value.store.record.value={...value.store.record.value,version:20,phase:'READY',round:1,notice:'Edited notice',checks:{one:true},notes:{one:'Checked'}};
  assert.equal(await value.store.briefImage(),first);
  assert.equal(value.calls.length,1);
  value.store.record.value={...value.store.record.value,revision:2};
  await value.store.briefImage();
  value.store.record.value={...value.store.record.value,id:'another-record'};
  await value.store.briefImage();
  assert.deepEqual(value.calls.map(call=>call.url),[
    'api/handovers/image-record/versions/1','api/handovers/image-record/versions/2','api/handovers/another-record/versions/2',
  ]);
  assert.equal(value.render.mock.callCount(),3);
});

test('maintenance refresh invalidates the preview by advancing its snapshot revision',async t=>{
  let store;
  const value=state(t,call=>{
    if(call.method==='GET')return response(snapshot(Number(call.url.split('/').at(-1))));
    assert.equal(call.url,'api/handovers/image-record/refresh-maintenance?compact=true');
    assert.deepEqual(call.body,{expected_version:1});
    const current=store.record.value;
    return response({...current,version:2,revision:2,snapshot:{...current.snapshot,supplemental:{maintenance:{status:'ok',source:'sample',data:[]}}}});
  });
  store=value.store;
  store.record.value={...store.record.value,snapshot:{...store.record.value.snapshot,supplemental:{maintenance:{status:'ok',source:'sample',data:[{summary_line:'到期前的维护'}]}}}};
  await store.briefImage();
  assert.equal(await store.refreshMaintenance(),true);
  await store.briefImage();
  assert.deepEqual(value.calls.map(call=>call.url),[
    'api/handovers/image-record/versions/1','api/handovers/image-record/refresh-maintenance?compact=true','api/handovers/image-record/versions/2',
  ]);
  assert.equal(value.render.mock.callCount(),2);
});

test('expiry during image rendering stops delivery and the next preview reads the updated version',async t=>{
  let store;
  const message='维护通告已更新，请重新核对预览。';
  const value=state(t,call=>{
    if(call.url.endsWith('/submit?compact=true'))
      return response({...store.record.value,phase:'READY',round:1,version:2});
    if(call.url.includes('/versions/'))return response(snapshot(Number(call.url.split('/').at(-1))));
    if(call.url.endsWith('/deliveries/brief?compact=true'))
      return {ok:false,status:409,text:async()=>JSON.stringify({error:{code:'MAINTENANCE_UPDATED',message}})};
    assert.equal(call.url,'api/handovers/image-record/summary');
    return response({...store.record.value,version:3,revision:2,snapshot:{...store.record.value.snapshot,
      supplemental:{maintenance:{status:'ok',source:'sample',data:[]}}}});
  });
  store=value.store;
  store.record.value={...store.record.value,snapshot:{...store.record.value.snapshot,
    supplemental:{maintenance:{status:'ok',source:'sample',data:[{summary_line:'即将结束的维护'}]}}}};
  assert.equal(await store.submit(),false);
  assert.equal(store.error.value,message);
  assert.equal(store.record.value.revision,2);
  assert.equal(store.record.value.phase,'READY');
  assert.deepEqual(value.calls.map(call=>call.url),[
    'api/handovers/image-record/submit?compact=true',
    'api/handovers/image-record/versions/1',
    'api/handovers/image-record/deliveries/brief?compact=true',
    'api/handovers/image-record/summary',
  ]);
  assert.equal(value.render.mock.callCount(),1);
  await store.briefImage();
  assert.equal(value.calls.at(-1).url,'api/handovers/image-record/versions/2');
  assert.equal(value.render.mock.callCount(),2);
});

for(const failureKind of ['read','render'])test('a failed image '+failureKind+' can be retried',async t=>{
  const value=state(t,(_call,calls)=>{
    if(failureKind==='read' && calls.length===1)throw new TypeError('offline');
    return response(snapshot());
  });
  if(failureKind==='render')value.render.mock.mockImplementationOnce(()=>{throw new Error('canvas failed');});
  await assert.rejects(value.store.briefImage());
  assert.equal(await value.store.briefImage(),'data:image/png;base64,preview');
  assert.equal(value.calls.length,2);
  assert.equal(value.render.mock.callCount(),failureKind==='read'?1:2);
});

test('an older failed request cannot clear a newer cached image',async t=>{
  const pending=[];
  const value=state(t,()=>new Promise((resolve,reject)=>pending.push({resolve,reject})));
  const old=value.store.briefImage(),rejected=assert.rejects(old);
  value.store.record.value={...value.store.record.value,revision:2};
  const current=value.store.briefImage();
  pending[1].resolve(response(snapshot(2)));
  await current;
  pending[0].reject(new TypeError('old request failed'));await rejected;
  assert.equal(value.store.briefImage(),current);
  assert.equal(value.calls.length,2);
  assert.equal(value.render.mock.callCount(),1);
});

test('a preview and complete handover reuse the image without fetching live history or rendering again',async t=>{
  let store;
  const value=state(t,call=>{
    if(call.method==='GET')return response(snapshot());
    const current=store.record.value,updated={...current,version:current.version+1};
    if(call.url.endsWith('/submit?compact=true')) {updated.phase='READY';updated.round=current.round+1;}
    if(call.url.includes('/deliveries/')){
      const kind=call.url.includes('/deliveries/brief')?'brief':'notice';
      updated.deliveries={...current.deliveries,[kind]:delivered(kind+'-task')};
      if (kind==='notice') updated.phase='PENDING_CONFIRM';
    }
    return response(updated);
  });
  store=value.store;
  const preview=await store.briefImage();
  assert.equal(await store.submit(),true);
  assert.deepEqual(value.calls.map(call=>[call.method,call.url]),[
    ['GET','api/handovers/image-record/versions/1'],
    ['POST','api/handovers/image-record/submit?compact=true'],
    ['POST','api/handovers/image-record/deliveries/brief?compact=true'],
    ['POST','api/handovers/image-record/deliveries/notice?compact=true'],
  ]);
  assert.equal(value.calls[2].body.image,preview);
  assert.deepEqual(value.calls.slice(1).map(call=>call.body.expected_version),[1,2,3]);
  assert.equal(value.render.mock.callCount(),1);
});

test('a failed image retries its original content, then sends the notice',async t=>{
  let store;
  const value=state(t,call=>{
    const kind=call.url.includes('/deliveries/brief')?'brief':'notice';
    return response({...store.record.value,version:store.record.value.version+1,
      phase:kind==='notice'?'PENDING_CONFIRM':'READY',
      deliveries:{...store.record.value.deliveries,[kind]:delivered(kind+'-task')}});
  });
  store=value.store;
  store.record.value={...store.record.value,phase:'READY',deliveries:{brief:{task_id:'saved-image',status:'failed'},notice:null}};
  store.record.value.snapshot.supplemental={maintenance:{status:'ok',source:'sample',data:[{summary_line:'已有图片任务的维护内容'}]}};
  assert.equal(await store.submit(),true);
  assert.deepEqual(value.calls.map(call=>call.url),[
    'api/handovers/image-record/deliveries/brief?compact=true',
    'api/handovers/image-record/deliveries/notice?compact=true',
  ]);
  assert.equal(Object.hasOwn(value.calls[0].body,'image'),false);
  assert.equal(value.render.mock.callCount(),0);
});

test('a new round sends both parts even when the prior round used the same revision',async t=>{
  let store;
  const value=state(t,call=>{
    const current=store.record.value;
    if(call.method==='GET')return response(snapshot());
    const updated={...current,version:current.version+1};
    if(call.url.endsWith('/submit?compact=true'))return response({...updated,round:2,phase:'READY',deliveries:{brief:null,notice:null}});
    const kind=call.url.includes('/deliveries/brief')?'brief':'notice';
    updated.deliveries={...current.deliveries,[kind]:delivered(kind+'-round-2')};
    updated.phase=kind==='notice'?'PENDING_CONFIRM':'READY';
    return response(updated);
  });
  store=value.store;
  store.record.value={...store.record.value,round:1,phase:'REJECTED',deliveries:{
    brief:{status:'success',task_id:'brief-round-1'},notice:{status:'success',task_id:'reject-round-1'}}};
  assert.equal(await store.prepareSubmit(),true);
  assert.equal(store.record.value.revision,1);
  assert.equal(await store.submit(),true);
  assert.deepEqual(value.calls.filter(call=>call.method==='POST').map(call=>call.url),[
    'api/handovers/image-record/submit?compact=true',
    'api/handovers/image-record/deliveries/brief?compact=true',
    'api/handovers/image-record/deliveries/notice?compact=true',
  ]);
  assert.ok(value.calls.find(call=>call.url.includes('/deliveries/brief')).body.image);
});

// Exercise the actual preview controller without requiring a browser canvas or DOM.
const componentUrl=new URL('../src/App.vue',import.meta.url);
const {descriptor}=parse(readFileSync(componentUrl,'utf8'));
const compiled=compileScript(descriptor,{id:'image-preview-test'}).content
  .replace(/^import (\w+) from ['"][^'"]+\.vue['"];$/gm,'const $1 = {};')
  .replace(/from ['"]([^'"]+)['"]/g,(_match,specifier)=>'from '+JSON.stringify(specifier.startsWith('.')?new URL(specifier,componentUrl).href:import.meta.resolve(specifier)));
const {default:App}=await import('data:text/javascript;base64,'+Buffer.from(compiled+'\n//# sourceURL=App.image-preview.test-setup.js').toString('base64'));
function preview(t,{delivered=false,failRender=false,handler}={}) {
  let unmount=()=>{};
  t.after(()=>unmount());
  browser(t);
  const calls=[],record=savedRecord();
  if(delivered)record.deliveries.brief={task_id:'saved-image',status:'success'};
  t.mock.method(globalThis,'fetch',(url,init)=>{
    calls.push([init.method,url]);
    if(url==='api/options')return response({today:record.handover_date,default_handover:'morning',runtime_mode:'demo'});
    if(url==='api/handovers/current')return response(record);
    if(url==='api/handovers/image-record/versions/1')return response(snapshot());
    if(handler)return handler(url,init);
    throw new Error('Unexpected request '+url);
  });
  const render=t.mock.method(BriefImage,'render',()=> 'data:image/png;base64,preview');
  if(failRender)render.mock.mockImplementationOnce(()=>{throw new Error('Image generation failed');});
  let api;
  const Component={...App,setup(props,context){api=App.setup(props,context);return ()=>null;}};
  const renderer=createRenderer({createComment:()=>({}),createText:()=>({}),createElement:()=>({}),
    insert(){},remove(){},setText(){},setElementText(){},patchProp(){},parentNode:()=>null,nextSibling:()=>null});
  const root={};renderer.render(h(Component),root);unmount=()=>renderer.render(null,root);
  return {api,calls,render};
}
const imageEvent=src=>({currentTarget:{getAttribute:name=>name==='src'?src:null}});

for (const entry of ['brief','notice','primary']) test(entry+' preview waits for maintenance refresh and displays the new revision',async t=>{
  let finish;
  const value=preview(t,{handler:(url,init)=>{
    if(url==='api/handovers/image-record/refresh-maintenance?compact=true') {
      assert.equal(init.method,'POST');
      return new Promise(resolve=>{finish=resolve;});
    }
    assert.equal(url,'api/handovers/image-record/versions/2');
    return response(snapshot(2));
  }});
  await settle();
  value.api.record.value={...value.api.record.value,notice:'人工编辑正文',notice_customized:true,
    exception_items:entry==='primary'?[]:[{id:'missing',group:'inspection',reason:''}],
    snapshot:{...value.api.record.value.snapshot,supplemental:{maintenance:{status:'ok',source:'sample',data:[{summary_line:'已过期维护'}]}}},
  };
  const opening=entry==='primary'?value.api.primary():value.api.previewOnly(entry);
  assert.equal(value.api.drawer.value,null);
  assert.equal(value.api.busy.value,true);
  assert.equal(value.render.mock.callCount(),0);
  const current=value.api.record.value;
  finish(response({...current,revision:2,version:2,snapshot:{...current.snapshot,supplemental:{maintenance:{status:'ok',source:'sample',data:[]}}}}));
  await opening;await settle();
  assert.equal(value.api.drawer.value,entry==='primary'?'notice':entry);
  assert.equal(value.api.record.value.revision,2);
  assert.equal(value.api.record.value.phase,'DRAFT');
  assert.equal(value.api.earlyPreview.value,entry!=='primary');
  assert.match(value.api.maintenanceNotice.value,/保留人工编辑/);
  value.api.info.value='';
  assert.match(value.api.maintenanceNotice.value,/维护通告已.*更新/);
  if(entry==='brief')assert.equal(value.calls.at(-1)[1],'api/handovers/image-record/versions/2');
  assert.equal(value.calls.filter(([,url])=>url.endsWith('/refresh-maintenance?compact=true')).length,1);
});

test('a failed maintenance refresh recovers the summary and leaves the preview closed',async t=>{
  let value;
  value=preview(t,{handler:url=>{
    if(url.endsWith('/refresh-maintenance?compact=true'))return {
      ok:false,status:409,text:async()=>JSON.stringify({error:{code:'VERSION_CONFLICT',message:'记录已更新，请核对最新内容。'}}),
    };
    assert.equal(url,'api/handovers/image-record/summary');
    const current=value.api.record.value;
    return response({...current,revision:2,version:2,snapshot:{...current.snapshot,supplemental:{maintenance:{status:'ok',source:'sample',data:[]}}}});
  }});
  await settle();
  value.api.record.value={...value.api.record.value,snapshot:{...value.api.record.value.snapshot,
    supplemental:{maintenance:{status:'ok',source:'sample',data:[{summary_line:'需重新核对的维护'}]}}}};
  await value.api.previewOnly('brief');
  assert.equal(value.api.drawer.value,null);
  assert.equal(value.api.record.value.revision,2);
  assert.match(value.api.error.value,/记录已更新/);
  assert.equal(value.api.busy.value,false);
  assert.equal(value.render.mock.callCount(),0);
  assert.deepEqual(value.calls.slice(2),[
    ['POST','api/handovers/image-record/refresh-maintenance?compact=true'],['GET','api/handovers/image-record/summary'],
  ]);
});

test('saved image failures are visible and retry loads a fresh URL before enabling download',async t=>{
  const value=preview(t,{delivered:true});await settle();
  value.api.drawer.value='brief';await settle();
  const failedUrl=value.api.image.value;
  assert.equal(failedUrl,'api/handovers/image-record/image?revision=1');
  assert.equal(value.api.imageLoading.value,true);
  value.api.imageFailed(imageEvent(failedUrl));
  assert.equal(value.api.image.value,'');
  assert.match(value.api.imageError.value,/图片读取失败/);
  assert.equal(value.api.imageLoading.value,false);
  await value.api.loadBriefPreview(true);
  assert.notEqual(value.api.image.value,failedUrl);
  assert.match(value.api.image.value,/&retry=\d+$/);
  assert.equal(value.api.imageError.value,'');
  assert.equal(value.api.imageLoading.value,true);
  value.api.imageLoaded(imageEvent(value.api.image.value));
  assert.equal(value.api.imageLoading.value,false);
  const loadedUrl=value.api.image.value;
  value.api.record.value={...value.api.record.value,version:2,notice:'Changed notice'};await settle();
  assert.equal(value.api.image.value,loadedUrl);
  assert.equal(value.api.imageLoading.value,false);
  assert.equal(value.render.mock.callCount(),0);
  assert.equal(value.calls.length,2);
});

test('generation failure leaves no downloadable image and can be retried in the preview',async t=>{
  const value=preview(t,{failRender:true});await settle();
  value.api.drawer.value='brief';await settle();
  assert.equal(value.api.image.value,'');
  assert.equal(value.api.imageLoading.value,false);
  assert.equal(value.api.imageError.value,'Image generation failed');
  await value.api.loadBriefPreview(true);
  assert.equal(value.api.image.value,'data:image/png;base64,preview');
  assert.equal(value.api.imageError.value,'');
  value.api.imageLoaded(imageEvent(value.api.image.value));
  assert.equal(value.api.imageLoading.value,false);
  assert.equal(value.render.mock.callCount(),2);
});


for (const tab of ['brief','notice']) test('confirming either preview tab invokes the paired handover: '+tab,async t=>{
  const value=preview(t);await settle();
  const sent=[];
  value.api.store.submit=async()=>{sent.push('pair');return true;};
  value.api.store.push=async()=>{throw new Error('Unexpected standalone send');};
  value.api.drawer.value=tab;
  await settle();
  if (tab==='brief') value.api.imageLoaded(imageEvent(value.api.image.value));
  value.api.dirtyNotice.value=true;
  await value.api.sendPreview();
  assert.deepEqual(sent,[]);
  value.api.dirtyNotice.value=false;
  await value.api.sendPreview();
  assert.deepEqual(sent,['pair']);
  assert.equal(value.api.page.value,'check');
  assert.equal(value.api.drawer.value,null);
});

for (const phase of ['REJECTED','CONFIRMED_WITH_NOTE']) test('the stage notice sends separately in '+phase,async t=>{
  const value=preview(t);await settle();
  value.api.record.value={...value.api.record.value,phase};
  value.api.drawer.value='notice';
  const sent=[];
  value.api.store.push=async kind=>{sent.push(kind);return true;};
  value.api.store.submit=async()=>{throw new Error('Unexpected paired send');};
  await value.api.sendPreview();
  assert.deepEqual(sent,['notice']);
});
