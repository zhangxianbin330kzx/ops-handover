import {test} from 'node:test';
import assert from 'node:assert/strict';
import {useHandover} from '../src/composables/useHandover.js';
import D from '../src/domain/ops-data.js';

const recordId = 'volume-handover';
const successTask = {status:'success',group_id:'100',receipt:{status:'simulated',receipt_id:'local-test'}};
const options = {today:'2026-10-29',default_handover:'morning',test_tools_enabled:true,runtime_mode:'demo'};
const outgoing = {userName:'张三',userAccount:'example_user_01',teamName:'运维团队-值班A岗',mobilePhone:'00000000000'};
const dispatch = {userName:'李四',userAccount:'example_user_02',teamName:'运维团队-值班调度',mobilePhone:'00000000000'};
const incoming = {userName:'王五',userAccount:'example_user_03',teamName:'运维团队-值班A岗',mobilePhone:'00000000000'};

function summaryRecord() {
  const group = status_counts => ({total:30,checked:0,record_total:30,status_counts,level_counts:{未提供:30},systems:['订单系统'],request_status:'ok'});
  return structuredClone({
    id:recordId, version:7, revision:2, round:1, handover_date:options.today, handover:'morning', phase:'PENDING_CONFIRM',runtime_mode:'demo',
    picks:{outgoing:D.memberKey(dispatch)}, manuals:[], advice_state:'pending', brief_item_ids:[],
    people:{outgoing:{kind:'ok',name:'李四'},incoming:{kind:'ok',name:'王五'}},
    checks:{'old-alert':true,'old-todo':false}, notes:{'old-alert':'保留已保存的批注'}, deliveries:{},
    snapshot:{
      fetched_at:'2026-10-29T00:30:00Z',source:'sample',runtime_mode:'demo',
      requests:['inspection','alerts','todos','duty'].map(key => ({key,status:'ok',source:'sample'})),
      duty:{handover:'morning',handover_date:options.today,
        outgoing:{duty_date:'2026-10-28',shift:'night_shift',person:outgoing,members:[outgoing,dispatch],note:''},
        incoming:{duty_date:options.today,shift:'day_shift',person:incoming,members:[incoming],note:''},
      },
    },
    summary:{total:90,checked:1,annotated:1,groups:{
      inspection:group({异常:30}), alerts:{...group({处理中:20,已关闭:10}),checked:1}, todos:group({未提供:30}),
    }},
  });
}

function progress(checked = 2, annotated = 1) {
  return {total:90,checked,annotated,groups:{
    inspection:{total:30,checked:0},alerts:{total:30,checked},todos:{total:30,checked:0},
  }};
}

function response(value, status = 200) { return {ok:status>=200 && status<300,status,text:async() => JSON.stringify(value)}; }

function withMaintenance(record, data = [{summary_line:'当天维护'}]) {
  return {...record,snapshot:{...record.snapshot,supplemental:{maintenance:{status:'ok',source:'sample',data,row_count:data.length}}}};
}

function browser(t, hash = '#current') {
  const previous = Object.getOwnPropertyDescriptor(globalThis, 'window'), history = [];
  const location = {hash};
  Object.defineProperty(globalThis, 'window', {configurable:true,value:{
    location,history:{replaceState:(...args) => { history.push(args); location.hash = String(args[2]); }},
  }});
  t.after(() => {
    if (previous) Object.defineProperty(globalThis, 'window', previous);
    else delete globalThis.window;
  });
  return history;
}

function mockApi(t, handler, saved = summaryRecord(), configuration = {}) {
  const hash = configuration.hash ?? '#current';
  browser(t,hash);
  const calls = [];
  t.mock.method(globalThis, 'fetch', async (url, init) => {
    const call = {url,method:init.method,body:init.body ? JSON.parse(init.body) : undefined};
    calls.push(call);
    if (url === 'api/options') return response(typeof configuration.options === 'function' ? configuration.options() : {...options,...configuration.options});
    if (url === 'api/handovers/current' && configuration.autoCurrent !== false && calls.filter(item => item.url === url).length === 1) return response(saved);
    if (hash && !hash.startsWith('#current') && url === 'api/handovers/'+recordId+'/summary' && calls.filter(item => item.url === url).length === 1) return response(saved);
    return handler(call, calls);
  });
  return calls;
}

const manualTodo = () => ({id:'9cc20189-b935-4168-a79f-4a2cc94dbf17',type:'人工补充',sys:'订单系统',
  title:'跟进磁盘清理',owner:'值班员',deadline:'',note:'保留交接说明',source:'人工补充'});

test('a saved collection exception unlocks handover while preserving the failed source',async t=>{
  const saved={...summaryRecord(),phase:'DRAFT'};
  saved.snapshot.requests.find(item=>item.key==='alerts').status='error';
  const note='已经检查告警网关，下一班需复核接口响应。';
  mockApi(t,call=>{
    assert.equal(call.method,'PATCH');
    assert.deepEqual(call.body,{expected_version:7,collection_exceptions:{alerts:note}});
    return response({...saved,version:8,revision:3,collection_exceptions:{alerts:note}});
  },saved);
  const state=useHandover();
  assert.equal(await state.initialize(),true);
  assert.equal(state.canSubmit.value,false);
  assert.deepEqual(state.gapSources.value.map(item=>item.key),['alerts']);
  assert.equal(await state.saveCollectionExceptions({alerts:note},7),true);
  assert.equal(state.canSubmit.value,true);
  assert.equal(state.failures.value.find(item=>item.key==='alerts').status,'error');
});

test('a committed manual todo with a lost response is verified by stable id and exact content without resending',async t=>{
  let saved={...summaryRecord(),phase:'DRAFT',manuals:[]};
  const todo=manualTodo();
  const calls=mockApi(t,call=>{
    if(call.method==='PATCH') {
      assert.deepEqual(Object.keys(call.body).sort(),['expected_version','manuals']);
      saved={...saved,version:8,revision:3,manuals:call.body.manuals};
      throw new TypeError('Injected response loss after commit');
    }
    assert.equal(call.url,'api/handovers/'+recordId+'/summary');
    return response(saved);
  },saved);
  const state=useHandover();await state.initialize();
  assert.equal(await state.saveManualTodo(todo,7),true);
  assert.equal(state.error.value,'');
  assert.equal(state.record.value.manuals.length,1);
  assert.equal(state.record.value.manuals[0].id,todo.id);
  assert.equal(calls.filter(call=>call.method==='PATCH').length,1);
});

test('retrying a manual save after a pre-commit network failure keeps one id and one row',async t=>{
  let saved={...summaryRecord(),phase:'DRAFT',manuals:[]},attempts=0;
  const todo=manualTodo();
  const calls=mockApi(t,call=>{
    if(call.method==='PATCH') {
      if(++attempts===1)throw new TypeError('Injected connection failure');
      saved={...saved,version:8,manuals:call.body.manuals};
    }
    return response(saved);
  },saved);
  const state=useHandover();await state.initialize();
  assert.equal(await state.saveManualTodo(todo,7),false);
  assert.equal(await state.saveManualTodo(todo,7),true);
  assert.deepEqual(calls.filter(call=>call.method==='PATCH').map(call=>call.body.manuals.map(item=>item.id)),[[todo.id],[todo.id]]);
  assert.equal(state.record.value.manuals.length,1);
});

for (const change of [{id:'dd1d0023-c8df-4756-9344-7ba6062a8693'},{note:'另一页面保存的不同内容'}])
test('a recovered manual record is not success when identity or content differs: '+JSON.stringify(change),async t=>{
  const todo=manualTodo(),saved={...summaryRecord(),phase:'DRAFT',manuals:[]};
  mockApi(t,call=>{
    if(call.method==='PATCH')throw new TypeError('Injected response loss');
    return response({...saved,version:8,manuals:[{...todo,...change}]});
  },saved);
  const state=useHandover();await state.initialize();
  assert.equal(await state.saveManualTodo(todo,7),false);
  assert.ok(state.error.value);
});

test('manual editing preserves other rows and sends the form version even after recovering a conflict',async t=>{
  const todo=manualTodo(),other={...todo,id:'dd1d0023-c8df-4756-9344-7ba6062a8693',title:'其他事项'};
  const saved={...summaryRecord(),phase:'DRAFT',manuals:[todo,other]};
  const changed={...todo,note:'其他页面先保存的修改'};
  const calls=mockApi(t,call=>call.method==='PATCH'
    ? response({error:{code:'VERSION_CONFLICT',message:'交接内容已更新，请重新读取后操作'}},409)
    : response({...saved,version:8,manuals:[changed,other]}),saved);
  const state=useHandover();await state.initialize();
  const draft={...todo,note:'当前页面草稿'};
  assert.equal(await state.saveManualTodo(draft,7),false);
  assert.equal(await state.saveManualTodo(draft,7),false);
  const patches=calls.filter(call=>call.method==='PATCH');
  assert.deepEqual(patches.map(call=>call.body.expected_version),[7,7]);
  assert.deepEqual(patches[0].body.manuals,[draft,other]);
  assert.deepEqual(state.record.value.manuals,[changed,other]);
});

for (const [label, saved, hash] of [
  ['absent maintenance',{...summaryRecord(),phase:'DRAFT'},'#current'],
  ['empty maintenance',withMaintenance({...summaryRecord(),phase:'DRAFT'},[]),'#current'],
  ['unavailable maintenance',{...summaryRecord(),phase:'DRAFT',snapshot:{...summaryRecord().snapshot,
    supplemental:{maintenance:{status:'error',data:[{summary_line:'不可用的旧数据'}]}}}},'#current'],
  ['history',withMaintenance({...summaryRecord(),phase:'DRAFT'}),'#history/'+recordId],
  ['pending confirmation',withMaintenance(summaryRecord()),'#current'],
  ['existing image task',withMaintenance({...summaryRecord(),phase:'READY',deliveries:{brief:{status:'failed'}}}),'#current'],
  ['existing notice task',withMaintenance({...summaryRecord(),phase:'READY',deliveries:{notice:{status:'unknown'}}}),'#current'],
  ['legacy draft notice task',withMaintenance({...summaryRecord(),phase:'DRAFT',deliveries:{notice:{status:'success'}}}),'#current'],
]) test('maintenance refresh does not write for '+label,async t=>{
  const calls=mockApi(t,call=>{throw new Error('Unexpected request '+call.url);},saved,{hash});
  const state=useHandover();
  assert.equal(await state.initialize(),true);
  assert.equal(await state.refreshMaintenance(),true);
  assert.equal(calls.length,2);
  assert.equal(state.record.value.revision,saved.revision);
});

for (const hash of ['#current','#test/'+recordId]) test('loading '+hash+' refreshes eligible maintenance before exposing the saved record',async t=>{
  const saved=withMaintenance({...summaryRecord(),phase:'DRAFT',notice:'人工编辑正文',notice_customized:true});
  const updated=withMaintenance({...saved,revision:3,version:8},[]);
  const calls=mockApi(t,call=>{
    assert.equal(call.url,'api/handovers/'+recordId+'/refresh-maintenance?compact=true');
    assert.equal(call.method,'POST');
    assert.deepEqual(call.body,{expected_version:7});
    return response(updated);
  },saved,{hash});
  const state=useHandover();
  assert.equal(await state.initialize(),true);
  assert.equal(calls.length,3);
  assert.equal(state.record.value.revision,3);
  assert.equal(state.record.value.phase,'DRAFT');
  assert.equal(state.record.value.notice,'人工编辑正文');
  assert.match(state.info.value,/维护通告已.*更新/);
  assert.match(state.info.value,/保留人工编辑/);
});

test('preview maintenance refresh bypasses reason gates, shares the busy lock, and changes no phase',async t=>{
  let finish;
  const calls=mockApi(t,call=>{
    assert.equal(call.url,'api/handovers/'+recordId+'/refresh-maintenance?compact=true');
    assert.deepEqual(call.body,{expected_version:7});
    return new Promise(resolve=>{finish=resolve;});
  });
  const state=useHandover();await state.initialize();
  const saved=withMaintenance({...state.record.value,phase:'DRAFT',exception_items:[{id:'missing',group:'inspection',reason:''}]});
  state.record.value=saved;
  assert.equal(state.canSubmit.value,false);
  const pending=state.refreshMaintenance();
  assert.equal(state.busy.value,true);
  assert.equal(await state.refreshMaintenance(),false);
  assert.equal(calls.length,3);
  finish(response(withMaintenance({...saved,revision:3,version:8},[])));
  assert.equal(await pending,true);
  assert.equal(state.record.value.phase,'DRAFT');
  assert.equal(state.record.value.revision,3);
  assert.equal(state.canSubmit.value,false);
  assert.equal(state.busy.value,false);
});

for (const [phase,action] of [['DRAFT','submit'],['READY','submit'],['REJECTED','prepareSubmit']])
  test(phase+' stops before delivery and reloads the new maintenance revision after submit conflict',async t=>{
    const saved=withMaintenance({...summaryRecord(),phase,deliveries:{brief:null,notice:null}});
    const updated=withMaintenance({...saved,revision:3,version:8},[]);
    const message='维护通告已更新，请重新核对预览后交班。';
    const calls=mockApi(t,call=>{
      if(call.url==='api/handovers/'+recordId+'/submit?compact=true')return response({error:{code:'MAINTENANCE_UPDATED',message}},409);
      assert.equal(call.url,'api/handovers/'+recordId+'/summary');
      assert.equal(call.method,'GET');
      return response(updated);
    });
    const state=useHandover();await state.initialize();state.record.value=saved;
    assert.equal(await state[action](),false);
    assert.deepEqual(calls.slice(2).map(call=>call.url),[
      'api/handovers/'+recordId+'/submit?compact=true','api/handovers/'+recordId+'/summary',
    ]);
    assert.equal(state.record.value.revision,3);
    assert.equal(state.record.value.phase,phase);
    assert.equal(state.error.value,message);
    assert.equal(state.busy.value,false);
  });

test('initialization uses summary without raw data and preserves cross-day role selection', async t => {
  const calls = mockApi(t, call => { throw new Error('Unexpected request '+call.url); });
  const state = useHandover();
  assert.equal(await state.initialize(), true);
  assert.deepEqual(calls.map(call => call.url), ['api/options','api/handovers/current']);
  assert.equal(calls[1].method, 'POST');
  assert.deepEqual(calls[1].body, {});
  assert.equal(state.record.value.snapshot.raw, undefined);
  assert.equal(state.record.value.items, undefined);
  assert.equal(state.model.value.duty.status, 'ok');
  assert.equal(state.model.value.duty.outgoing.duty_date, '2026-10-28');
  assert.equal(D.rolePerson(state.model.value.duty, 'outgoing').name, '李四');
  assert.equal(D.rolePerson(state.model.value.duty, 'incoming').name, '王五');
  assert.equal(state.record.value.summary.groups.alerts.record_total, 30);
  assert.equal(state.day.value, options.today);
  assert.equal(state.shift.value, 'N');
  assert.equal(state.error.value, '');
  assert.equal(state.context.value, 'current');
  assert.equal(state.page.value, 'work');
  assert.equal(state.isHistory.value, false);
  assert.equal(window.location.hash, '#current');
});

test('one-item compact check merges state and retains summary metadata without refetching a full record', async t => {
  const initial = summaryRecord();
  const calls = mockApi(t, call => {
    assert.equal(call.url, 'api/handovers/'+recordId+'/checks?compact=true');
    assert.equal(call.method, 'PATCH');
    assert.deepEqual(call.body, {expected_version:7,item_id:'new-alert',checked:true,note:'新记录已核对'});
    return response({id:recordId,version:8,checks:{'new-alert':true},notes:{'new-alert':'新记录已核对'},progress:progress(2,2)});
  }, initial);
  const state = useHandover();
  await state.initialize();
  assert.equal(await state.check('new-alert',{checked:true,note:'新记录已核对'}), true);
  assert.equal(state.record.value.version, 8);
  assert.deepEqual(state.record.value.checks, {'old-alert':true,'old-todo':false,'new-alert':true});
  assert.deepEqual(state.record.value.notes, {'old-alert':'保留已保存的批注','new-alert':'新记录已核对'});
  assert.equal(state.record.value.summary.checked, 2);
  assert.equal(state.record.value.summary.annotated, 2);
  for (const key of ['inspection','alerts','todos']) {
    const group = state.record.value.summary.groups[key];
    assert.equal(group.record_total, 30);
    assert.deepEqual(group.status_counts, initial.summary.groups[key].status_counts);
    assert.deepEqual(group.level_counts, initial.summary.groups[key].level_counts);
    assert.deepEqual(group.systems, initial.summary.groups[key].systems);
    assert.equal(group.request_status, 'ok');
  }
  assert.equal(state.record.value.summary.groups.alerts.checked, 2);
  assert.equal(calls.length, 3);
  assert.equal(calls.filter(call => call.method === 'GET').length, 1);
  assert.equal(calls.some(call => call.url === 'api/handovers/'+recordId), false);
  assert.equal(state.busy.value, false);
});

test('compact updates retain explicit false checks and empty notes', async t => {
  mockApi(t, call => {
    assert.deepEqual(call.body, {expected_version:7,item_id:'old-alert',checked:false,note:''});
    return response({id:recordId,version:8,checks:{'old-alert':false},notes:{'old-alert':''},progress:progress(0,0)});
  });
  const state = useHandover();
  await state.initialize();
  assert.equal(await state.check('old-alert',{checked:false,note:''}), true);
  assert.equal(state.record.value.checks['old-alert'], false);
  assert.equal(state.record.value.notes['old-alert'], '');
  assert.equal(state.record.value.checks['old-todo'], false);
  assert.equal(state.record.value.summary.groups.alerts.record_total, 30);
});

test('bulk writes send only explicit page selection IDs and the current optimistic version', async t => {
  const ids = ['alert-page-2-1','alert-page-2-3'];
  const calls = mockApi(t, call => {
    assert.equal(call.url, 'api/handovers/'+recordId+'/checks/bulk?compact=true');
    assert.equal(call.method, 'POST');
    assert.deepEqual(call.body, {expected_version:7,group:'all',item_ids:ids,checked:true});
    return response({id:recordId,version:8,checks:Object.fromEntries(ids.map(id => [id,true])),notes:{},progress:progress(3)});
  });
  const state = useHandover();
  await state.initialize();
  assert.equal(await state.bulk(ids,true), true);
  assert.equal(state.record.value.version, 8);
  assert.equal(state.record.value.checks['old-alert'], true);
  for (const id of ids) assert.equal(state.record.value.checks[id], true);
  assert.equal(state.record.value.notes['old-alert'], '保留已保存的批注');
  assert.equal(calls.length, 3);
});

test('a lost mutation response is not replayed and summary recovery adopts saved server state', async t => {
  const recovered = summaryRecord();
  recovered.version = 8;
  recovered.checks['new-alert'] = true;
  recovered.summary.checked = 2;
  recovered.summary.groups.alerts.checked = 2;
  const calls = mockApi(t, call => {
    if (call.method === 'PATCH') throw new TypeError('connection lost after server commit');
    assert.equal(call.method, 'GET');
    assert.equal(call.url, 'api/handovers/'+recordId+'/summary');
    return response(recovered);
  });
  const state = useHandover();
  await state.initialize();
  assert.equal(await state.check('new-alert',{checked:true}), false);
  assert.equal(calls.filter(call => call.method === 'PATCH').length, 1);
  assert.deepEqual(calls.slice(2).map(call => [call.method,call.url]), [
    ['PATCH','api/handovers/'+recordId+'/checks?compact=true'],
    ['GET','api/handovers/'+recordId+'/summary'],
  ]);
  assert.equal(state.record.value.version, 8);
  assert.equal(state.record.value.checks['new-alert'], true);
  assert.match(state.error.value, /浏览器连接 OPS 接口失败/);
  assert.equal(state.info.value, '');
  assert.equal(state.busy.value, false);
});

test('if recovery also fails, the last saved view and original mutation error remain', async t => {
  const initial = summaryRecord();
  const calls = mockApi(t, call => call.method === 'PATCH'
    ? response({error:{message:'核对版本冲突',code:'VERSION_CONFLICT'}},409)
    : response({error:{message:'暂时无法读取',code:'UNAVAILABLE'}},503), initial);
  const state = useHandover();
  await state.initialize();
  assert.equal(await state.check('new-alert',{checked:true}), false);
  assert.equal(state.error.value, '核对版本冲突');
  assert.equal(state.record.value.version, 7);
  assert.deepEqual(state.record.value.checks, initial.checks);
  assert.deepEqual(state.record.value.notes, initial.notes);
  assert.equal(calls.filter(call => call.method === 'PATCH').length, 1);
  assert.equal(calls.length, 4);
  assert.equal(state.busy.value, false);
});

test('creating again after a lost compact response reuses its request identity', async t => {
  const initial = summaryRecord(), created = new Map();
  let failFirstResponse = true;
  const calls = mockApi(t, call => {
    if (call.method === 'POST' && call.url === 'api/handovers?compact=true') {
      assert.equal(call.body.scenario, 'demo30');
      assert.equal(call.body.handover_date, options.today);
      assert.equal(call.body.handover, 'morning');
      if (!created.has(call.body.request_id)) created.set(call.body.request_id, 'created-'+(created.size+1));
      if (failFirstResponse) { failFirstResponse = false; throw new TypeError('response lost'); }
      return response({...initial,id:created.get(call.body.request_id),version:1,revision:1,phase:'DRAFT'});
    }
    assert.equal(call.url, 'api/handovers/'+recordId+'/summary');
    return response(initial);
  }, initial);
  const state = useHandover();
  await state.initialize();
  assert.equal(await state.create(), false);
  assert.equal(state.record.value.id, recordId);
  assert.match(state.error.value, /浏览器连接 OPS 接口失败/);
  assert.equal(await state.create(), true);
  const writes = calls.filter(call => call.method === 'POST' && call.url === 'api/handovers?compact=true');
  assert.equal(writes.length, 2);
  assert.ok(writes[0].body.request_id);
  assert.equal(writes[1].body.request_id, writes[0].body.request_id);
  assert.equal(created.size, 1);
  assert.equal(state.record.value.id, 'created-1');
  assert.equal(state.error.value, '');
  assert.equal(state.context.value, 'test');
  assert.equal(state.page.value, 'work');
  assert.equal(window.location.hash, '#test/created-1');
  assert.deepEqual(calls.slice(2).map(call => [call.method,call.url]), [
    ['POST','api/handovers?compact=true'],
    ['GET','api/handovers/'+recordId+'/summary'],
    ['POST','api/handovers?compact=true'],
  ]);
});

for (const hash of ['', '#current']) test('default current entry '+(hash || '(empty hash)')+' reuses a confirmed record without browsing or creating a demo', async t => {
  const confirmed = {...summaryRecord(),phase:'CONFIRMED',version:50};
  const calls = mockApi(t, call => { throw new Error('Unexpected request '+call.url); }, confirmed, {hash});
  const state = useHandover();
  assert.equal(await state.initialize(), true);
  assert.equal(state.record.value.id, confirmed.id);
  assert.equal(state.record.value.phase, 'CONFIRMED');
  assert.equal(state.context.value, 'current');
  assert.equal(state.page.value, 'work');
  assert.deepEqual(calls.map(call => [call.method,call.url]), [['GET','api/options'],['POST','api/handovers/current']]);
  assert.deepEqual(calls[1].body, {});
  assert.equal(window.location.hash, '#current');
});

test('opening the history list initializes without creating or selecting a handover', async t => {
  const list = [{id:'old-handover',phase:'CONFIRMED'},{id:'demo-record',phase:'DRAFT'}];
  const calls = mockApi(t, call => {
    assert.equal(call.url, 'api/handovers');
    assert.equal(call.method, 'GET');
    return response(list);
  }, summaryRecord(), {hash:'#history'});
  const state = useHandover();
  assert.equal(await state.initialize(), true);
  assert.equal(state.record.value, null);
  assert.equal(state.context.value, 'history');
  assert.equal(state.page.value, 'history');
  assert.equal(state.isHistory.value, true);
  assert.deepEqual(state.history.value, list);
  assert.equal(calls.every(call => call.method === 'GET'), true);
  assert.equal(window.location.hash, '#history');
});

for (const hash of ['#history/'+recordId, '#'+recordId]) test(hash+' opens the record only as read-only history', async t => {
  const saved = {...summaryRecord(),phase:'DRAFT'};
  const calls = mockApi(t, call => { throw new Error('Unexpected request '+call.url); }, saved, {hash});
  const state = useHandover();
  assert.equal(await state.initialize(), true);
  assert.equal(state.record.value.id, recordId);
  assert.equal(state.context.value, 'history');
  assert.equal(state.isHistory.value, true);
  assert.equal(state.editable.value, false);
  assert.equal(state.canSubmit.value, false);
  assert.deepEqual(calls.map(call => [call.method,call.url]), [['GET','api/options'],['GET','api/handovers/'+recordId+'/summary']]);
  assert.equal(window.location.hash, '#history/'+recordId);
});

test('history context rejects every record mutation without sending a write request', async t => {
  const saved = {...summaryRecord(),phase:'DRAFT'};
  const calls = mockApi(t, call => {
    if (call.method === 'GET' && call.url === 'api/handovers/'+recordId+'/summary') return response(saved);
    throw new Error('Unexpected request '+call.method+' '+call.url);
  }, saved, {hash:'#history/'+recordId});
  const state = useHandover();
  await state.initialize();
  const actions = [
    ['saveDraft',() => state.saveDraft({manuals:[]})],
    ['pick',() => state.pick('outgoing',D.memberKey(dispatch))],
    ['push',() => state.push('brief')],
    ['submit',() => state.submit()],
    ['prepareSubmit',() => state.prepareSubmit()],
    ['saveNotice',() => state.saveNotice({expected_version:7,context:'v2:handover-1',content:'人工消息'})],
    ['check',() => state.check('old-alert',{checked:true})],
    ['bulk',() => state.bulk(['old-alert'],true)],
    ['confirm',() => state.confirm()],
    ['refresh',() => state.refresh()],
    ['create',() => state.create()],
  ];
  for (const [name, action] of actions) {
    assert.equal(await action(), false, name+' must refuse history writes');
    assert.equal(state.context.value, 'history', name+' must preserve history context');
    assert.equal(state.record.value.id, recordId);
  }
  assert.equal(calls.every(call => call.method === 'GET'), true);
  assert.equal(window.location.hash, '#history/'+recordId);
});

test('loading a historical record and then the history list never writes and clears the active record', async t => {
  const saved = {...summaryRecord(),id:'another-handover',phase:'DRAFT'};
  const calls = mockApi(t, call => {
    assert.equal(call.method, 'GET');
    if (call.url === 'api/handovers/another-handover/summary') return response(saved);
    assert.equal(call.url, 'api/handovers');
    return response([{id:saved.id}]);
  });
  const state = useHandover();
  await state.initialize();
  const beforeLoad = calls.length;
  assert.equal(await state.load(saved.id), true);
  assert.equal(state.context.value, 'history');
  assert.equal(state.isHistory.value, true);
  assert.equal(state.editable.value, false);
  assert.equal(state.canSubmit.value, false);
  assert.equal(state.record.value.id, saved.id);
  assert.equal(window.location.hash, '#history/'+saved.id);
  assert.equal(await state.loadHistory(), true);
  assert.equal(state.record.value, null);
  assert.equal(state.context.value, 'history');
  assert.equal(state.page.value, 'history');
  assert.equal(window.location.hash, '#history');
  assert.equal(calls.slice(beforeLoad).every(call => call.method === 'GET'), true);
});

for (const enabled of [false, true]) test('test record routes respect test_tools_enabled='+enabled, async t => {
  const saved = {...summaryRecord(),phase:'DRAFT'};
  const calls = mockApi(t, call => { throw new Error('Unexpected request '+call.url); }, saved, {hash:'#test/'+recordId,options:{test_tools_enabled:enabled}});
  const state = useHandover();
  assert.equal(await state.initialize(), true);
  assert.equal(state.record.value.id, recordId);
  assert.equal(state.context.value, enabled ? 'test' : 'history');
  assert.equal(state.isHistory.value, !enabled);
  assert.equal(state.editable.value, enabled);
  assert.equal(state.canSubmit.value, enabled);
  assert.equal(calls.every(call => call.method === 'GET'), true);
  assert.equal(window.location.hash, (enabled ? '#test/' : '#history/')+recordId);
});

test('disabled test tools reject demo creation from the current workspace without a create request', async t => {
  const calls = mockApi(t, call => { throw new Error('Unexpected request '+call.url); }, {...summaryRecord(),phase:'DRAFT'}, {options:{test_tools_enabled:false}});
  const state = useHandover();
  await state.initialize();
  const beforeCreate = calls.length;
  assert.equal(await state.create(), false);
  assert.equal(calls.slice(beforeCreate).some(call => call.method !== 'GET'), false);
  assert.equal(calls.some(call => call.url === 'api/handovers' && call.method === 'POST'), false);
  assert.equal(state.context.value, 'current');
  assert.equal(state.record.value.id, recordId);
  assert.equal(window.location.hash, '#current');
});

test('enterCurrent refreshes the date and uses the current endpoint instead of adopting the open demo record', async t => {
  let optionsReads = 0;
  const freshOptions = {...options,today:'2026-10-30',default_handover:'evening'};
  const current = {...summaryRecord(),id:'next-current',handover_date:freshOptions.today,handover:'evening',phase:'CONFIRMED'};
  const calls = mockApi(t, call => {
    assert.equal(call.url, 'api/handovers/current');
    assert.equal(call.method, 'POST');
    assert.deepEqual(call.body, {});
    return response(current);
  }, summaryRecord(), {hash:'#test/'+recordId,autoCurrent:false,options:() => ++optionsReads === 1 ? options : freshOptions});
  const state = useHandover();
  await state.initialize();
  assert.equal(state.context.value, 'test');
  state.setPage('check');
  const beforeEnter = calls.length;
  assert.equal(await state.enterCurrent(), true);
  assert.deepEqual(calls.slice(beforeEnter).map(call => [call.method,call.url]), [['GET','api/options'],['POST','api/handovers/current']]);
  assert.equal(state.record.value.id, current.id);
  assert.equal(state.record.value.phase, 'CONFIRMED');
  assert.equal(state.day.value, freshOptions.today);
  assert.equal(state.handover.value, 'evening');
  assert.equal(state.context.value, 'current');
  assert.equal(state.page.value, 'work');
  assert.equal(window.location.hash, '#current');
});

for (const direction of ['morning','evening']) test('explicit current '+direction+' direction is retained through navigation and refresh', async t => {
  const directed = {...summaryRecord(),handover:direction};
  const calls = mockApi(t, call => {
    assert.equal(call.url, 'api/handovers/current');
    assert.equal(call.method, 'POST');
    assert.deepEqual(call.body, {handover:direction});
    return response(directed);
  });
  const state = useHandover();
  await state.initialize();
  assert.equal(await state.enterCurrent(direction), true);
  assert.equal(window.location.hash, '#current/'+direction);
  const refreshed = useHandover(), beforeRefresh = calls.length;
  assert.equal(await refreshed.initialize(), true);
  assert.deepEqual(calls.slice(beforeRefresh).map(call => [call.method,call.url]), [['GET','api/options'],['POST','api/handovers/current']]);
  assert.equal(refreshed.context.value, 'current');
  assert.equal(refreshed.handover.value, direction);
  assert.equal(window.location.hash, '#current/'+direction);
});

test('switching work/check subpages preserves the selected record and context without requests', async t => {
  const calls = mockApi(t, call => { throw new Error('Unexpected request '+call.url); });
  const state = useHandover();
  await state.initialize();
  const previous = state.record.value, count = calls.length;
  state.setPage('check');
  assert.equal(state.page.value, 'check');
  assert.equal(state.record.value, previous);
  assert.equal(state.context.value, 'current');
  state.setPage('work');
  assert.equal(state.page.value, 'work');
  assert.equal(state.record.value, previous);
  assert.equal(calls.length, count);
  assert.equal(window.location.hash, '#current');
});

test('preparing a handover does not send before the user reviews the generated notice', async t => {
  const saved={...summaryRecord(),phase:'DRAFT',round:0};
  const prepared={...saved,phase:'READY',round:1,version:8,notice:'待确认消息',notice_context:'v2:handover-1'};
  const calls=mockApi(t, call => {
    assert.equal(call.url,'api/handovers/'+recordId+'/submit?compact=true');
    assert.equal(call.method,'POST');
    return response(prepared);
  },saved);
  const state=useHandover();
  await state.initialize();
  assert.equal(await state.prepareSubmit(),true);
  assert.equal(state.record.value.phase,'READY');
  assert.equal(calls.filter(call=>call.url.includes('/deliveries/')).length,0);
  assert.equal(state.record.value.notice,'待确认消息');
});

test('editing and resetting a message use the captured context and version without sending', async t => {
  let saved={...summaryRecord(),notice:'自动正文',notice_generated:'自动正文',notice_context:'v2:handover-1',notice_customized:false};
  const calls=mockApi(t, call => {
    if(call.url==='api/handovers/'+recordId+'/notice?compact=true') {
      assert.equal(call.method,'PUT');
      assert.equal(call.body.context,saved.notice_context);
      assert.equal(call.body.expected_version,saved.version);
      saved={...saved,version:saved.version+1,notice:call.body.content??saved.notice_generated,notice_customized:call.body.content!==null};
      return response(saved);
    }
    throw new Error('Unexpected request '+call.url);
  },saved);
  const state=useHandover();
  await state.initialize();
  assert.equal(await state.saveNotice({expected_version:7,context:'v2:handover-1',content:'  人工编辑\n保留格式  '}),true);
  assert.equal(state.record.value.notice,'  人工编辑\n保留格式  ');
  assert.equal(await state.saveNotice({expected_version:8,context:'v2:handover-1',content:null}),true);
  assert.equal(state.record.value.notice,'自动正文');
  assert.equal(calls.filter(call=>call.url.includes('/deliveries/')).length,0);
});

test('a stale message edit is not silently rebased onto the newest record version', async t => {
  const saved={...summaryRecord(),version:8,notice:'他人最新正文',notice_context:'v2:handover-1'};
  const calls=mockApi(t, call => {
    if(call.url==='api/handovers/'+recordId+'/notice?compact=true') {
      assert.equal(call.body.expected_version,7);
      return response({error:{code:'STALE_VERSION',message:'记录已更新'}},409);
    }
    assert.equal(call.url,'api/handovers/'+recordId+'/summary');
    return response(saved);
  },saved);
  const state=useHandover();
  await state.initialize();
  assert.equal(await state.saveNotice({expected_version:7,context:'v2:handover-1',content:'旧页面的修改'}),false);
  assert.equal(state.record.value.notice,'他人最新正文');
  assert.equal(calls.filter(call=>call.method==='PUT').length,1);
});

function productionRecord() {
  const saved=summaryRecord();
  saved.phase='DRAFT';saved.runtime_mode='production';saved.advice_state=null;
  saved.snapshot.runtime_mode='production';saved.snapshot.source='upstream';
  saved.snapshot.requests=saved.snapshot.requests.map(item=>({...item,source:'upstream'}));
  return saved;
}

test('production blocks demo tools and AI adoption even when the test-tools flag is true', async t=>{
  const saved=productionRecord();
  const calls=mockApi(t,()=>{throw new Error('Unexpected write');},saved,{options:{runtime_mode:'production',test_tools_enabled:true}});
  const state=useHandover();
  assert.equal(await state.initialize(),true);
  const before=calls.length;
  assert.equal(state.demoEnabled.value,false);
  assert.equal(await state.create('demo30'),false);
  assert.equal(await state.saveDraft({advice_state:'adopt'}),false);
  assert.equal(await state.saveDraft({manuals:[{title:'模拟建议',source:'AI 演示'}]}),false);
  assert.equal(calls.length,before);
  assert.match(state.error.value,/演示 AI/);
});

test('production current record cannot submit when a core source is missing or contains samples', async t=>{
  const saved=productionRecord();
  saved.snapshot.requests.find(item=>item.key==='alerts').source='sample';
  saved.snapshot.requests.find(item=>item.key==='inspection').status='unconfigured';
  mockApi(t,()=>{throw new Error('Unexpected request');},saved,{options:{runtime_mode:'production'}});
  const state=useHandover();await state.initialize();
  assert.equal(state.canSubmit.value,false);
  assert.deepEqual(state.failures.value.map(item=>[item.key,item.status]),[['inspection','unconfigured'],['alerts','error']]);
});

test('production options preserve a historical demo identity and force test bookmarks to read-only', async t=>{
  const saved=summaryRecord();saved.phase='DRAFT';
  const calls=mockApi(t,()=>{throw new Error('Unexpected request');},saved,{hash:'#test/'+recordId,options:{runtime_mode:'production',test_tools_enabled:true}});
  const state=useHandover();
  assert.equal(await state.initialize(),true);
  assert.equal(state.context.value,'history');
  assert.equal(state.isHistory.value,true);
  assert.equal(state.editable.value,false);
  assert.equal(state.model.value.runtimeMode,'demo');
  assert.equal(state.record.value.snapshot.source,'sample');
  assert.equal(state.demoEnabled.value,false);
  assert.equal(calls.some(call=>call.method!=='GET'),false);
});


test('confirmation accepts one compact response without a summary reload or push', async t => {
  const saved=summaryRecord();
  saved.summary.checked=saved.summary.total;
  for(const group of Object.values(saved.summary.groups))group.checked=group.total;
  const confirmed={...saved,version:saved.version+1,phase:'CONFIRMED',confirmed_at:'2026-11-02T12:00:00+08:00',notice:'接班确认通知'};
  let finish;
  const result=new Promise(resolve=>{finish=resolve;});
  const calls=mockApi(t,call=>{
    assert.equal(call.url,'api/handovers/'+recordId+'/confirm?compact=true');
    assert.equal(call.method,'POST');
    assert.deepEqual(call.body,{expected_version:saved.version});
    return result;
  },saved);
  const state=useHandover();
  await state.initialize();
  const before=calls.length;
  const pending=state.confirm();
  assert.equal(state.busy.value,true);
  assert.equal(state.record.value.phase,'PENDING_CONFIRM');
  assert.equal(await state.confirm(),false);
  finish(response(confirmed));
  assert.equal(await pending,true);
  assert.equal(state.busy.value,false);
  assert.equal(state.record.value.phase,'CONFIRMED');
  assert.equal(state.record.value.version,confirmed.version);
  assert.equal(state.record.value.notice,confirmed.notice);
  assert.deepEqual(state.record.value.summary,confirmed.summary);
  assert.deepEqual(calls.slice(before).map(call=>[call.method,call.url]),[
    ['POST','api/handovers/'+recordId+'/confirm?compact=true'],
  ]);
});

for(const lostResponse of [false,true])test('confirmation failure recovers saved state without retry or push; lost response='+lostResponse,async t=>{
  const saved=summaryRecord();
  const recovered=lostResponse?{...saved,phase:'CONFIRMED',version:saved.version+1}:saved;
  const calls=mockApi(t,call=>{
    if(call.url==='api/handovers/'+recordId+'/confirm?compact=true'){
      if(lostResponse)throw new TypeError('simulated connection interrupted');
      return response({error:{code:'VERSION_CONFLICT',message:'记录已变化，请刷新'}},409);
    }
    assert.equal(call.url,'api/handovers/'+recordId+'/summary');
    assert.equal(call.method,'GET');
    return response(recovered);
  },saved);
  const state=useHandover();
  await state.initialize();
  const before=calls.length;
  assert.equal(await state.confirm(),false);
  assert.equal(state.busy.value,false);
  assert.equal(state.record.value.phase,recovered.phase);
  assert.equal(state.record.value.version,recovered.version);
  assert.ok(state.error.value);
  assert.deepEqual(calls.slice(before).map(call=>[call.method,call.url]),[
    ['POST','api/handovers/'+recordId+'/confirm?compact=true'],['GET','api/handovers/'+recordId+'/summary'],
  ]);
});


for (const [name,path,method,action] of [
  ['draft','','PATCH',state=>state.saveDraft({manuals:[]})],
  ['role','','PATCH',state=>state.pick('outgoing','selected-member')],
  ['recollect','/recollect','POST',state=>state.refresh()],
  ['prepare','/submit','POST',state=>state.prepareSubmit()],
  ['notice delivery','/deliveries/notice','POST',state=>state.push('notice')],
]) test(name+' accepts the saved compact response in one request',async t=>{
  const saved={...summaryRecord(),phase:name==='notice delivery'?'CONFIRMED':'DRAFT'};
  const updated={...saved,version:8,notice:'server result'};
  if (name==='notice delivery') updated.deliveries={notice:successTask};
  const calls=mockApi(t,call=>{
    assert.equal(call.url,'api/handovers/'+recordId+path+'?compact=true');
    assert.equal(call.method,method);
    assert.equal(call.body.expected_version,7);
    return response(updated);
  },saved);
  const state=useHandover();await state.initialize();
  assert.equal(await action(state),true);
  assert.equal(state.record.value.version,8);
  assert.equal(state.record.value.notice,'server result');
  assert.equal(calls.length,3);
});


test('missing exception reasons block handover until the isolated reason patch succeeds',async t=>{
  const item={id:'inspection-example',group:'inspection',title:'示例异常',reason:' '};
  const saved={...summaryRecord(),phase:'DRAFT',exception_items:[item]};
  const calls=mockApi(t,call=>{
    assert.equal(call.method,'PATCH');
    assert.equal(call.url,'api/handovers/'+recordId+'?compact=true');
    assert.deepEqual(call.body,{expected_version:saved.version,exception_reasons:{'inspection-example':'已核实现场情况'}});
    return response({...saved,version:8,revision:3,exception_items:[{...item,reason:'已核实现场情况'}]});
  },saved);
  const state=useHandover();await state.initialize();
  assert.equal(state.canSubmit.value,false);
  assert.equal(await state.submit(),false);
  assert.equal(await state.prepareSubmit(),false);
  assert.equal(calls.length,2);
  assert.equal(await state.saveExceptionReasons({'inspection-example':'已核实现场情况'}),true);
  assert.equal(state.missingReasons.value.length,0);
  assert.equal(state.canSubmit.value,true);
});

for (const phase of ['DRAFT','REJECTED','READY','PENDING_CONFIRM','CONFIRMED']) test(phase+' applies filler validation only when starting a new handover',async t=>{
  const saved={...summaryRecord(),phase,exception_gate_active:['DRAFT','REJECTED','READY'].includes(phase),
    exception_items:[{id:'old',group:'inspection',title:'历史说明',reason:'已处理'}]};
  mockApi(t,call=>{throw new Error('Unexpected request '+call.url);},saved);
  const state=useHandover();await state.initialize();
  const shouldBlock=['DRAFT','REJECTED'].includes(phase);
  assert.equal(state.missingReasons.value.length,shouldBlock?1:0);
  if (shouldBlock) {
    assert.match(state.handoverBlock.value,/补充具体原因/);
    assert.equal(await state.prepareSubmit(),false);
  }
});

test('reason saving returns the specific server error to the editor and preserves the saved record',async t=>{
  const saved={...summaryRecord(),phase:'DRAFT'};
  const message='模板仍有未填写的占位符，请替换为实际情况';
  mockApi(t,call=>call.method==='PATCH'
    ? response({error:{code:'INVALID_EXCEPTION_REASON',message}},422)
    : response(saved),saved);
  const state=useHandover();await state.initialize();
  await assert.rejects(state.saveExceptionReasons({'old':'【请填写：具体原因】'}),{message});
  assert.equal(state.error.value,message);
  assert.equal(state.record.value.revision,saved.revision);
});

for (const [phase,role] of [['DRAFT','outgoing'],['REJECTED','incoming'],['READY','incoming']])
  test(phase+' cannot prepare or send a handover with '+role+' still unspecified',async t=>{
    const saved={...summaryRecord(),phase};
    saved.people[role]={kind:'pending',name:'待指定'};
    const calls=mockApi(t,()=>{throw new Error('Unexpected request');},saved);
    const state=useHandover();await state.initialize();
    assert.equal(state.canSubmit.value,false);
    assert.equal(state.handoverBlock.value,'请选择有效的交班人和接班人。');
    assert.equal(await state.prepareSubmit(),false);
    assert.equal(await state.submit(),false);
    assert.equal(state.error.value,state.handoverBlock.value);
    assert.equal(calls.length,2);
  });

for (const role of ['outgoing','incoming']) test('confirmation cannot close with '+role+' still unspecified',async t=>{
  const saved=summaryRecord();
  saved.people[role]={kind:'pending',name:'待指定'};
  saved.summary.checked=saved.summary.total;
  for (const group of Object.values(saved.summary.groups)) group.checked=group.total;
  const calls=mockApi(t,()=>{throw new Error('Unexpected request');},saved);
  const state=useHandover();await state.initialize();
  assert.equal(await state.confirm(),false);
  assert.equal(state.error.value,'请选择有效的交班人和接班人。');
  assert.equal(state.record.value.phase,'PENDING_CONFIRM');
  assert.equal(calls.length,2);
});

test('saving an explicit dispatcher choice clears the personnel gate without requiring an A post',async t=>{
  const saved={...summaryRecord(),phase:'DRAFT',picks:{}};
  saved.people.outgoing={kind:'pending',name:'待指定'};
  saved.snapshot.duty.outgoing.person=null;
  saved.snapshot.duty.outgoing.members=[dispatch];
  const calls=mockApi(t,call=>{
    assert.equal(call.method,'PATCH');
    assert.deepEqual(call.body.picks,{outgoing:D.memberKey(dispatch)});
    return response({...saved,version:8,picks:call.body.picks,
      people:{...saved.people,outgoing:{kind:'ok',name:dispatch.userName,source:'10月28日晚班 调度'}}});
  },saved);
  const state=useHandover();await state.initialize();
  assert.equal(state.canSubmit.value,false);
  assert.equal(await state.pick('outgoing',D.memberKey(dispatch)),true);
  assert.equal(state.canSubmit.value,true);
  assert.equal(state.handoverBlock.value,'');
  assert.equal(calls.length,3);
});

test('a successful image and failed notice resume only the notice in the saved round',async t=>{
  const saved={...summaryRecord(),phase:'READY',deliveries:{brief:successTask,notice:{status:'failed',group_id:'100'}}};
  const calls=mockApi(t,call=>{
    assert.equal(call.url,'api/handovers/'+recordId+'/deliveries/notice?compact=true');
    assert.equal(call.body.expected_version,saved.version);
    return response({...saved,version:8,phase:'PENDING_CONFIRM',deliveries:{...saved.deliveries,notice:successTask}});
  },saved);
  const state=useHandover();await state.initialize();
  assert.equal(await state.submit(),true);
  assert.equal(calls.length,3);
  assert.equal(state.record.value.deliveries.brief.group_id,'100');
});

test('a legacy READY round can finish its notice even though its historical exceptions have no reasons',async t=>{
  const saved={...summaryRecord(),phase:'READY',exception_gate_active:false,
    exception_items:[{id:'old-item',group:'inspection',title:'历史异常',reason:''}],
    deliveries:{brief:successTask,notice:{status:'failed'}}};
  const calls=mockApi(t,call=>{
    assert.equal(call.url,'api/handovers/'+recordId+'/deliveries/notice?compact=true');
    return response({...saved,version:8,phase:'PENDING_CONFIRM',deliveries:{...saved.deliveries,notice:successTask}});
  },saved);
  const state=useHandover();await state.initialize();
  assert.equal(state.canSubmit.value,true);
  assert.equal(state.record.value.exception_items[0].reason,'');
  assert.equal(await state.submit(),true);
  assert.equal(calls.length,3);
});

for(const [kind,status] of [['brief','sending'],['notice','unknown']])test('handover stops before new writes for '+kind+' '+status,async t=>{
  const saved={...summaryRecord(),phase:'READY',deliveries:{brief:null,notice:null,[kind]:{status}}};
  const calls=mockApi(t,()=>{throw new Error('Unexpected request');},saved);
  const state=useHandover();await state.initialize();
  assert.equal(state.canSubmit.value,false);
  assert.equal(await state.submit(),false);
  assert.equal(calls.length,2);
});

test('a rejected image stops the chain and reloads saved state without sending the notice',async t=>{
  const saved={...summaryRecord(),phase:'READY',deliveries:{brief:{status:'failed'},notice:null}};
  const calls=mockApi(t,call=>call.method==='GET'?response(saved):response({error:{code:'DELIVERY_FAILED',message:'图片发送失败'}},502),saved);
  const state=useHandover();await state.initialize();
  assert.equal(await state.submit(),false);
  assert.deepEqual(calls.slice(2).map(call=>[call.method,call.url]),[
    ['POST','api/handovers/'+recordId+'/deliveries/brief?compact=true'],['GET','api/handovers/'+recordId+'/summary'],
  ]);
  assert.match(state.error.value,/图片发送失败/);
});

test('draft preview does not expose independent image or notice delivery',async t=>{
  const saved={...summaryRecord(),phase:'DRAFT'};
  const calls=mockApi(t,()=>{throw new Error('Unexpected request');},saved);
  const state=useHandover();await state.initialize();
  assert.equal(await state.push('brief'),false);
  assert.equal(await state.push('notice'),false);
  assert.equal(calls.length,2);
});

for (const interruptedBody of [false,true]) for (const [outcome,delivery,round,success] of [
  ['saved same-round receipt',successTask,1,true],
  ['sending',{status:'sending'},1,false],
  ['missing receipt',{status:'success'},1,false],
  ['unrelated round',successTask,2,false],
]) test('lost closure response reconciles without resending: '+outcome+', interrupted body='+interruptedBody,async t=>{
  const saved={...summaryRecord(),phase:'CONFIRMED',round:1};
  const calls=mockApi(t,call=>{
    if(call.method==='POST') {
      if(interruptedBody)return {ok:true,status:200,text:async()=>{throw new TypeError('body interrupted');}};
      throw new TypeError('connection lost');
    }
    return response({...saved,version:8,round,deliveries:{notice:delivery}});
  },saved);
  const state=useHandover();await state.initialize();
  assert.equal(await state.push('notice'),success);
  assert.equal(!state.error.value,success);
  assert.deepEqual(calls.slice(2).map(c=>c.method),['POST','GET']);
});

test('HTTP success without a valid notice receipt does not report success',async t=>{
  const saved={...summaryRecord(),phase:'CONFIRMED'};
  mockApi(t,()=>response({...saved,deliveries:{notice:{status:'success',receipt:{status:'sent'}}}}),saved);
  const state=useHandover();await state.initialize();
  assert.equal(await state.push('notice'),false);
  assert.match(state.error.value,/有效回执/);
});

test('the snapshot dispatch defaults are used for both roles and a saved override takes precedence',async t=>{
  const saved=summaryRecord();
  saved.picks={};
  const incomingDispatcher={...dispatch,userName:'示例接班调度',userAccount:'incoming-dispatch'};
  saved.snapshot.duty.outgoing.person=dispatch;
  saved.snapshot.duty.incoming.members=[incoming,incomingDispatcher];
  saved.snapshot.duty.incoming.person=incomingDispatcher;
  mockApi(t,()=>{throw new Error('Unexpected request');},saved);
  const state=useHandover();await state.initialize();
  assert.equal(D.rolePerson(state.model.value.duty,'outgoing').key,D.memberKey(dispatch));
  assert.equal(D.rolePerson(state.model.value.duty,'incoming').key,D.memberKey(incomingDispatcher));
  state.record.value={...saved,picks:{incoming:D.memberKey(incoming)}};
  assert.equal(D.rolePerson(state.model.value.duty,'incoming').key,D.memberKey(incoming));
  assert.equal(state.model.value.duty.outgoing.duty_date,'2026-10-28');
});
