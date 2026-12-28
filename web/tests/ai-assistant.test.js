import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {compileScript, compileTemplate, parse} from '@vue/compiler-sfc';
import {effectScope, h, shallowRef} from 'vue';
import {renderToString} from 'vue/server-renderer';
import {assistantHistory, useAiAssistant} from '../src/composables/useAiAssistant.js';

const record = (values={}) => ({id:'handover/one', revision:2, version:5, ...values});
const ready = {configured:true, mode:'adapter', message:'模型已配置'};
const answer = (current=record(), values={}) => ({answer:'需要核查一项异常。', evidence:[{id:'alert-1', title:'告警记录', module:'alerts'}],
  context:{record_id:current.id, revision:current.revision, version:current.version, collected_at:'2026-11-09T10:00:00+08:00',
    handover_date:'2026-11-09', handover:'morning', source:'sample', truncated:false}, ...values});
const query = (values={}) => ({module:'alerts', label:'告警', status:'ok', source:'upstream',
  queried_at:'2026-11-09T11:30:00+08:00', scope:{handover_date:'2026-11-09', handover:'morning'}, truncated:false, ...values});
function setup(t, handler=()=>answer()) {
  const current = shallowRef(record()), calls = [], scope = effectScope();
  const state = scope.run(() => useAiAssistant(current, async (path, options) => {
    calls.push({path, ...options});
    return path === '/assistant/status' ? ready : handler(path, options);
  }));
  t.after(() => scope.stop());
  return {...state, current, calls, scope};
}

test('no question is sent without gateway configuration or a selected record', async t => {
  const state = setup(t);
  state.draft.value = '谁接班？';
  assert.equal(await state.send(), false);
  assert.equal(state.calls.length, 0);
  state.status.value = {configured:false, mode:'adapter', message:'等待接入'};
  assert.equal(await state.send(), false);
  await state.loadStatus();
  state.current.value = null;
  state.draft.value = '谁接班？';
  assert.equal(state.canSend.value, false);
  assert.equal(await state.send(), false);
  assert.equal(state.calls.length, 1);
});

test('questions use the exact record version and plain conversation history', async t => {
  const state = setup(t);
  await state.loadStatus();
  state.draft.value = '  谁接班？  ';
  assert.equal(await state.send(), true);
  assert.deepEqual(state.calls[1], {path:'/handovers/handover%2Fone/assistant', method:'POST', timeout:95000,
    body:{expected_version:5, revision:2, question:'谁接班？', history:[]}});
  assert.equal(state.draft.value, '');
  assert.equal(state.messages.value[1].evidence[0].id, 'alert-1');
  assert.deepEqual(state.messages.value[1].queries, []);
  state.draft.value = '还有哪些异常？';
  await state.send();
  assert.deepEqual(state.calls[2].body.history, [{role:'user',content:'谁接班？'}, {role:'assistant',content:'需要核查一项异常。'}]);
});

test('busy state prevents duplicate sends and preserves the pending question', async t => {
  let finish;
  const state = setup(t, () => new Promise(resolve => { finish = resolve; }));
  await state.loadStatus();
  state.draft.value = '分析异常';
  const pending = state.send();
  assert.equal(state.busy.value, true);
  assert.equal(state.pendingQuestion.value, '分析异常');
  assert.equal(await state.send(), false);
  assert.equal(state.calls.length, 2);
  finish(answer());
  assert.equal(await pending, true);
  assert.equal(state.busy.value, false);
});

for (const values of [{id:'another'}, {revision:3}, {version:6}]) {
  test('context change clears conversation and discards an in-flight reply: '+JSON.stringify(values), async t => {
    let finish;
    const state = setup(t, () => new Promise(resolve => { finish = resolve; }));
    await state.loadStatus();
    state.messages.value = [{role:'user',content:'旧问题'},{role:'assistant',content:'旧回答'}];
    state.draft.value = '正在查询';
    const pending = state.send();
    state.current.value = record(values);
    assert.deepEqual(state.messages.value, []);
    assert.equal(state.draft.value, '');
    assert.equal(state.busy.value, false);
    assert.match(state.notice.value, /已清空旧会话/);
    finish(answer());
    assert.equal(await pending, false);
    assert.deepEqual(state.messages.value, []);
  });
}

test('failures retain the draft for retry without polluting conversation history', async t => {
  let fail = true;
  const state = setup(t, () => { if (fail) throw Object.assign(new Error('超时'), {code:'TIMEOUT'}); return answer(); });
  await state.loadStatus();
  state.draft.value = '分析异常';
  assert.equal(await state.send(), false);
  assert.equal(state.draft.value, '分析异常');
  assert.match(state.error.value, /问题已保留/);
  assert.deepEqual(state.messages.value, []);
  assert.equal(state.canSend.value, true);
  fail = false;
  assert.equal(await state.send(), true);
  assert.deepEqual(state.calls[2].body.history, []);
});

test('mismatched reply context and stale server errors require a record refresh', async t => {
  const state = setup(t, () => answer(record({version:6})));
  await state.loadStatus(); state.draft.value = '分析异常';
  assert.equal(await state.send(), false);
  assert.equal(state.stale.value, true);
  assert.equal(state.canSend.value, false);
  assert.match(state.error.value, /刷新交接页面/);
  assert.deepEqual(state.messages.value, []);
  state.current.value = record({version:6});
  assert.equal(state.stale.value, false);
  const conflict = setup(t, () => { throw Object.assign(new Error('旧版本'), {code:'STALE_REVISION'}); });
  await conflict.loadStatus(); conflict.draft.value = '继续';
  await conflict.send();
  assert.equal(conflict.stale.value, true);
  assert.match(conflict.error.value, /刷新交接页面/);
});

test('a removed gateway configuration disables sending and retains the question', async t => {
  const state = setup(t, () => { throw Object.assign(new Error('未配置'), {code:'ASSISTANT_UNCONFIGURED'}); });
  await state.loadStatus(); state.draft.value = '分析异常';
  assert.equal(await state.send(), false);
  assert.equal(state.configured.value, false);
  assert.equal(state.canSend.value, false);
  assert.equal(state.draft.value, '分析异常');
});

test('history retains complete recent pairs within both limits', () => {
  const pairs = Array.from({length:10}, (_, index) => [{role:'user',content:'问题'+index}, {role:'assistant',content:'回答'+index}]).flat();
  assert.equal(assistantHistory(pairs).length, 12);
  assert.equal(assistantHistory(pairs)[0].content, '问题4');
  const long = Array.from({length:5}, () => [{role:'user',content:'问'.repeat(2000)}, {role:'assistant',content:'答'.repeat(12000)}]).flat();
  assert.equal(assistantHistory(long).length, 4);
  assert.equal(assistantHistory(long).reduce((sum,item)=>sum+item.content.length,0), 28000);
});

test('invalid responses and overlong questions never enter the conversation', async t => {
  const state = setup(t, () => answer(record(), {answer:''}));
  await state.loadStatus(); state.draft.value = '问'.repeat(2001);
  assert.equal(await state.send(), false);
  assert.equal(state.calls.length, 1);
  state.draft.value = '问题';
  assert.equal(await state.send(), false);
  assert.match(state.error.value, /格式无效/);
  assert.deepEqual(state.messages.value, []);
});

test('disposed assistant ignores late replies', async t => {
  let finish;
  const state = setup(t, () => new Promise(resolve => { finish = resolve; }));
  await state.loadStatus(); state.draft.value = '问题';
  const pending = state.send(); state.scope.stop();
  finish(answer());
  assert.equal(await pending, false);
  assert.deepEqual(state.messages.value, []);
});

test('up to four query results retain their source, status, scope and time without entering chat history', async t => {
  const queries = ['ok','unconfigured','no_data','error'].map((status,index) => query({status,
    module:['alerts','inspection','batch','todos'][index], source:index?'sample':'upstream', truncated:index===3}));
  const state = setup(t, () => answer(record(), {queries}));
  await state.loadStatus(); state.draft.value = '查询最新数据';
  assert.equal(await state.send(), true);
  assert.deepEqual(state.messages.value[1].queries, queries);
  state.draft.value = '继续分析';
  await state.send();
  assert.deepEqual(state.calls[2].body.history, [{role:'user',content:'查询最新数据'}, {role:'assistant',content:'需要核查一项异常。'}]);
});

test('invalid query metadata preserves the question and rejects a potentially misleading answer', async t => {
  for (const queries of [null, Array.from({length:5},()=>query()), [query({status:'normal'})], [query({source:'live'})],
    [query({scope:{handover_date:'2026-11-09',handover:'current'}})], [query({queried_at:null})], [query({truncated:'false'})]]) {
    const state = setup(t, () => answer(record(), {queries}));
    await state.loadStatus(); state.draft.value = '查询最新数据';
    assert.equal(await state.send(), false);
    assert.equal(state.draft.value, '查询最新数据');
    assert.match(state.error.value, /查询记录格式无效/);
    assert.deepEqual(state.messages.value, []);
    assert.equal(state.canSend.value, true);
  }
});

test('server query timeout retains the question and a busy response preserves its specific message', async t => {
  for (const [code,message,expected] of [['ASSISTANT_TIMEOUT','deadline','本次分析总时间超限（包含模型与业务查询），问题已保留。'],
    ['ASSISTANT_BUSY','助手正在处理其他请求，请稍后重试','助手正在处理其他请求，请稍后重试']]) {
    const state = setup(t, () => { throw Object.assign(new Error(message), {code}); });
    await state.loadStatus(); state.draft.value = '查询最新数据';
    assert.equal(await state.send(), false);
    assert.equal(state.error.value, expected);
    assert.equal(state.draft.value, '查询最新数据');
    assert.equal(state.canSend.value, true);
  }
});

test('browser timeout does not claim model timeout and preserves the diagnostic id', async t => {
  const state = setup(t, () => { throw Object.assign(new Error('timeout'), {code:'TIMEOUT',requestId:'trace-browser-123'}); });
  await state.loadStatus(); state.draft.value = '查询最新数据';
  assert.equal(await state.send(),false);
  assert.match(state.error.value,/浏览器等待助手响应超时/);
  assert.match(state.error.value,/诊断编号：trace-browser-123/);
  assert.ok(!state.error.value.includes('模型超时'));
  assert.equal(state.draft.value,'查询最新数据');
});

// Render the real template so answer and source text cannot become executable markup.
async function loadComponent(name) {
const componentUrl = new URL('../src/components/'+name+'.vue', import.meta.url);
const {descriptor, errors} = parse(readFileSync(componentUrl, 'utf8'));
assert.deepEqual(errors, [], name+' parses without errors');
const script = compileScript(descriptor, {id:'ai-assistant-test'});
const template = compileTemplate({source:descriptor.template.content, filename:componentUrl.pathname, id:'ai-assistant-test',
  compilerOptions:{bindingMetadata:script.bindings}});
assert.deepEqual(template.errors, [], name+' template compiles without errors');
const code = (script.content.replace('export default', 'const AiAssistantComponent =') + '\n' + template.code +
  '\nAiAssistantComponent.render = render; export default AiAssistantComponent;')
  .replace(/import (\w+) from ['"]([^'"]+\.(?:jpg|png))['"];?/g,(_,name,path)=>'const '+name+'='+JSON.stringify(new URL(path,componentUrl).href)+';')
  .replace(/from ['"]([^'"]+)['"]/g, (_,path) => 'from '+JSON.stringify(path.startsWith('.')?new URL(path,componentUrl).href:import.meta.resolve(path)));
return (await import('data:text/javascript;base64,'+Buffer.from(code).toString('base64'))).default;
}
const AiAssistant=await loadComponent('AiAssistant');
const AiAssistantPanel=await loadComponent('AiAssistantPanel');

test('assistant answers and evidence are rendered as escaped plain text', async () => {
  const unsafe = '<img src=x onerror="alert(1)"><script>alert(2)</script>';
  const Component = {...AiAssistantPanel, setup(props, context) {
    const state = AiAssistantPanel.setup(props, context);
    state.status.value = ready;
    state.messages.value = [{role:'user',content:unsafe}, {role:'assistant',content:unsafe,
      evidence:[{id:unsafe,title:unsafe,module:unsafe}], context:answer().context}];
    return state;
  }};
  const html = await renderToString(h(Component, {record:record()}));
  assert.match(html, /&lt;img src=x onerror=&quot;alert\(1\)&quot;&gt;/);
  assert.match(html, /&lt;script&gt;alert\(2\)&lt;\/script&gt;/);
  assert.doesNotMatch(html, /<(?:img|script)\b/);
  assert.match(html, /来源依据/);
});

test('unconfigured assistant renders a truthful entry state with disabled send', async () => {
  const Component = {...AiAssistantPanel, setup(props, context) {
    const state = AiAssistantPanel.setup(props, context);
    state.status.value = {configured:false, mode:'adapter', message:'内网模型尚未接入'};
    state.draft.value = '分析异常';
    return state;
  }};
  const html = await renderToString(h(Component, {record:record()}));
  assert.match(html, /内网模型尚未接入/);
  assert.match(html, /class="ai-send" disabled/);
  assert.doesNotMatch(html, /class="ai-message assistant"/);
});

test('query result labels distinguish success, missing configuration, no result, failure and inapplicable scope', async () => {
  for (const [status,label] of [['ok','查询成功'],['unconfigured','未接入'],['no_data','未返回结果'],
    ['error','查询失败'],['unavailable_scope','不适用此交接']]) {
    const Component = {...AiAssistantPanel, setup(props, context) {
      const state = AiAssistantPanel.setup(props, context);
      state.status.value = ready;
      state.messages.value = [{role:'assistant',content:'请核查来源记录。',evidence:[],context:answer().context,
        queries:[query({status,source:'sample',truncated:true})]}];
      return state;
    }};
    const html = await renderToString(h(Component, {record:record()}));
    assert.match(html, /本次查询/);
    assert.ok(html.includes(label));
    assert.match(html, /样例查询/);
    assert.match(html, /查询于 2026-11-09 11:30:00/);
    assert.match(html, /样例 · 快照 10:00/);
    assert.match(html, /2026-11-09 · 早上交接/);
    assert.match(html, /查询结果仅纳入部分记录/);
    assert.doesNotMatch(html, /已恢复|无数据|正常/);
  }
});

test('query labels, dates and timestamps remain escaped plain text', async () => {
  const unsafe = '<img src=x onerror="alert(1)">';
  const Component = {...AiAssistantPanel, setup(props, context) {
    const state = AiAssistantPanel.setup(props, context);
    state.status.value = ready;
    state.messages.value = [{role:'assistant',content:'请核查记录。',evidence:[],context:answer().context,
      queries:[query({label:unsafe,queried_at:unsafe,scope:{handover_date:unsafe,handover:'evening'}})]}];
    return state;
  }};
  const html = await renderToString(h(Component, {record:record()}));
  assert.equal(html.split('&lt;img src=x onerror=&quot;alert(1)&quot;&gt;').length-1, 3);
  assert.doesNotMatch(html, /<img\b/);
});

test('pending analysis only describes possible querying without claiming completion', async () => {
  const Component = {...AiAssistantPanel, setup(props, context) {
    const state = AiAssistantPanel.setup(props, context);
    state.status.value = ready; state.busy.value = true; state.pendingQuestion.value = '查询最新数据';
    return state;
  }};
  const html = await renderToString(h(Component, {record:record()}));
  assert.match(html, /正在分析，必要时只读查询最新数据…/);
  assert.doesNotMatch(html, /查询成功|本次查询/);
});

test('assistant context keeps a compact date, sample marker and collection time without internal version labels', async () => {
  const Component={...AiAssistantPanel, setup(props,context) {
    const state=AiAssistantPanel.setup(props,context);state.status.value=ready;return state;
  }};
  const value=record({handover_date:'2026-11-09',handover:'morning',snapshot:{source:'sample',fetched_at:'2026-11-09T10:05:42+08:00'}});
  const html=await renderToString(h(Component,{record:value}));
  assert.match(html,/11\/09 · 早上交接/);
  assert.match(html,/class="ai-source">样例/);
  assert.match(html,/采集 10:05/);
  assert.match(html,/title="2026-11-09 10:05:42"/);
  assert.doesNotMatch(html,/内容 V|状态 5|交接快照采集于/);
  value.snapshot.fetched_at='2026-11-08T23:45:00+08:00';
  const older=await renderToString(h(Component,{record:value}));
  assert.match(older,/采集 11\/08 23:45/);
});

async function floatingAssistant() {
  let state,captured=null;
  const Component={...AiAssistant,setup(props,context) { state=AiAssistant.setup(props,context);return state; }};
  await renderToString(h(Component,{record:record()}));
  const target={closest:()=>null,getBoundingClientRect:()=>({left:1116,top:636}),focus(){},
    setPointerCapture:id=>{captured=id;},hasPointerCapture:id=>captured===id,releasePointerCapture:()=>{captured=null;}};
  state.launcher.value=target;
  state.viewport.value={left:0,top:0,width:1200,height:800};
  state.position.value=state.defaultPosition();
  const event=(x,y,values={})=>({pointerId:1,button:0,isPrimary:true,clientX:x,clientY:y,target,currentTarget:target,...values});
  return {state,event,target,captured:()=>captured};
}

test('a real drag changes position and consumes its click without toggling the assistant',async()=>{
  const {state,event,captured}=await floatingAssistant();
  state.open.value=true;
  assert.deepEqual(state.position.value,{x:1116,y:636});
  state.startDrag(event(1146,666));assert.equal(captured(),1);
  state.moveDrag(event(600,400));
  assert.equal(state.dragging.value,true);assert.deepEqual(state.position.value,{x:570,y:370});
  state.endDrag(event(600,400,{type:'pointerup'}));
  assert.equal(state.dragging.value,false);assert.equal(captured(),null);
  state.activate({detail:1});assert.equal(state.open.value,true);
  state.activate({detail:0});assert.equal(state.open.value,false);
});

test('small pointer movement remains a click, and canceled or unrelated pointers cannot toggle or move it',async()=>{
  const {state,event}=await floatingAssistant();state.open.value=true;
  state.startDrag(event(1146,666));state.moveDrag(event(1149,668));
  assert.equal(state.dragging.value,false);assert.deepEqual(state.position.value,{x:1116,y:636});
  state.endDrag(event(1149,668,{type:'pointerup'}));state.activate({detail:1});
  assert.equal(state.open.value,false);
  state.startDrag(event(1146,666));state.moveDrag(event(400,400,{pointerId:2}));
  assert.deepEqual(state.position.value,{x:1116,y:636});
  state.endDrag(event(1146,666,{type:'pointercancel'}));state.activate({detail:1});
  assert.equal(state.open.value,false);
});

test('dragging and keyboard moves stay in the viewport and Home restores the lower-right default',async()=>{
  const {state,event}=await floatingAssistant();
  state.startDrag(event(1146,666));state.moveDrag(event(-500,-500));
  assert.deepEqual(state.position.value,{x:12,y:12});
  state.moveDrag(event(3000,3000));assert.deepEqual(state.position.value,{x:1128,y:728});
  state.endDrag(event(3000,3000,{type:'pointerup'}));
  const key=value=>({key:value,preventDefault(){}});
  state.moveByKey(key('ArrowLeft'));assert.equal(state.position.value.x,1112);
  state.moveByKey({...key('ArrowUp'),shiftKey:true});assert.equal(state.position.value.y,688);
  state.moveByKey(key('Home'));assert.deepEqual(state.position.value,{x:1116,y:636});
});

test('the panel stays reachable at every viewport edge including a mobile visual viewport',async()=>{
  const {state}=await floatingAssistant();
  for (const view of [{left:0,top:0,width:1200,height:800},{left:0,top:210,width:390,height:340}]) {
    state.viewport.value=view;
    for (const point of [{x:0,y:0},{x:1200,y:800},{x:190,y:390}]) {
      state.position.value=state.bounded(point);
      const style=state.panelStyle.value,x=parseFloat(style.left),y=parseFloat(style.top);
      assert.ok(x>=view.left+12 && y>=view.top+12);
      assert.ok(x+parseFloat(style.width)<=view.left+view.width-12);
      assert.ok(y+parseFloat(style.height)<=view.top+view.height-12);
    }
  }
});
