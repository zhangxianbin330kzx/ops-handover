import {test} from 'node:test';
import assert from 'node:assert/strict';
import {ApiError, apiUrl, request} from '../src/api.js';

function response(data, status = 200) {
  return {ok:status >= 200 && status < 300,status,text:async()=>JSON.stringify(data)};
}

test('API and saved image URLs stay inside the deployed root or ops prefix', () => {
  for (const prefix of ['/', '/ops/']) {
    const base = 'https://ops.example.invalid'+prefix+'#history/saved-record';
    assert.equal(new URL(apiUrl('/options'),base).pathname,prefix+'api/options');
    const savedImage = new URL(apiUrl('/handovers/saved-record/image?revision=3'),base);
    assert.equal(savedImage.pathname,prefix+'api/handovers/saved-record/image');
    assert.equal(savedImage.search,'?revision=3');
  }
});

test('reads use the local API and return server data without cached responses', async t => {
  const data = {id:'saved-record',version:4};
  const fetch = t.mock.method(globalThis,'fetch',async()=>response(data));
  assert.deepEqual(await request('/handovers/saved-record'), data);
  const [url,options] = fetch.mock.calls[0].arguments;
  assert.equal(url, 'api/handovers/saved-record');
  assert.equal(options.method, 'GET');
  assert.equal(options.cache, 'no-store');
  assert.equal(options.body, undefined);
});

test('writes retain expected version and request identity in one JSON request', async t => {
  const fetch = t.mock.method(globalThis,'fetch',async()=>response({version:5}));
  const body = {expected_version:4,request_id:'retry-identity',manuals:[{title:'补充事项'}]};
  await request('/handovers/saved-record',{method:'PATCH',body});
  assert.equal(fetch.mock.callCount(), 1);
  const [,options] = fetch.mock.calls[0].arguments;
  assert.equal(options.method, 'PATCH');
  assert.equal(options.headers['Content-Type'], 'application/json');
  assert.deepEqual(JSON.parse(options.body), body);
});

test('application errors preserve server status and code for conflicts', async t => {
  t.mock.method(globalThis,'fetch',async()=>response({error:{message:'记录已更新，请重新载入',code:'VERSION_CONFLICT'}},409));
  await assert.rejects(request('/handovers/saved-record'), error => {
    assert.ok(error instanceof ApiError);
    assert.equal(error.status, 409);
    assert.equal(error.code, 'VERSION_CONFLICT');
    assert.equal(error.message, '记录已更新，请重新载入');
    assert.match(error.requestId, /^[A-Za-z0-9_-]{8,64}$/);
    return true;
  });
});

test('Structured validation errors retain useful detail and their HTTP status', async t => {
  t.mock.method(globalThis,'fetch',async()=>response({detail:[{msg:'handover_date is required'},{msg:'invalid handover direction'}]},422));
  await assert.rejects(request('/handovers',{method:'POST',body:{}}), error => {
    assert.equal(error.status, 422);
    assert.equal(error.message, 'handover_date is required；invalid handover direction');
    return true;
  });
});

test('invalid JSON cannot be mistaken for success or a network failure', async t => {
  t.mock.method(globalThis,'fetch',async()=>({ok:true,status:200,text:async()=>'{broken'}));
  await assert.rejects(request('/options'), error => {
    assert.ok(error instanceof ApiError);
    assert.equal(error.status, 200);
    assert.match(error.message, /不是有效 JSON/);
    assert.equal(error.code, 'HTTP_INVALID_JSON');
    return true;
  });
});

test('connection failure reports unavailable backend without retrying the write', async t => {
  const fetch = t.mock.method(globalThis,'fetch',async()=>{throw new TypeError('fetch failed');});
  await assert.rejects(request('/handovers',{method:'POST',body:{request_id:'same-id'}}), error => {
    assert.equal(error.status, 0);
    assert.equal(error.code, 'NETWORK');
    assert.match(error.message, /浏览器连接 OPS 接口失败/);
    return true;
  });
  assert.equal(fetch.mock.callCount(), 1);
});

test('a timed out write is an unknown result and is never automatically replayed', async t => {
  const fetch = t.mock.method(globalThis,'fetch',async(url,{signal})=>new Promise((resolve,reject)=>{
    signal.addEventListener('abort',()=>reject(new DOMException('Aborted','AbortError')),{once:true});
  }));
  await assert.rejects(request('/handovers/saved-record/submit',{method:'POST',body:{expected_version:4},timeout:5}), error => {
    assert.ok(error instanceof ApiError);
    assert.equal(error.code, 'TIMEOUT');
    assert.equal(error.status, 0);
    assert.match(error.message, /结果未确认；请先查看已保存状态/);
    return true;
  });
  assert.equal(fetch.mock.callCount(), 1);
});

test('timeout while reading the response body retains the uncertain write outcome', async t => {
  const fetch = t.mock.method(globalThis,'fetch',async(url,{signal})=>({
    ok:true,status:200,text:()=>new Promise((resolve,reject)=>{
      signal.addEventListener('abort',()=>reject(signal.reason),{once:true});
    }),
  }));
  await assert.rejects(request('/handovers/test/deliveries/notice',{method:'POST',timeout:5}),
    error => error.code === 'TIMEOUT');
  assert.equal(fetch.mock.callCount(),1);
});

for (const [status,text,mime,redirected,code] of [
  [504,'<html>timeout</html>','text/html',false,'HTTP_GATEWAY_TIMEOUT'],
  [502,'<html>bad gateway</html>','text/html',false,'HTTP_GATEWAY_ERROR'],
  [500,'failure','text/plain',false,'HTTP_SERVER_ERROR'],
  [403,'denied','text/plain',false,'HTTP_ACCESS_DENIED'],
  [200,'<html>login</html>','text/html',true,'HTTP_REDIRECT_RESPONSE'],
  [200,'<html>index</html>','text/html',false,'HTTP_HTML_RESPONSE'],
  [200,'','application/json',false,'HTTP_EMPTY_RESPONSE'],
  [200,'{"truncated":','application/json',false,'HTTP_INVALID_JSON'],
]) {
  test('classifies non-JSON HTTP response: '+code, async t => {
    const logs = t.mock.method(console,'warn',()=>{});
    t.mock.method(globalThis,'fetch',async()=>({ok:status===200,status,redirected,
      headers:new Headers({'Content-Type':mime}), text:async()=>text}));
    await assert.rejects(request('/handovers/id/assistant'), error => {
      assert.equal(error.code,code);
      assert.equal(error.status,status);
      assert.match(error.message,/诊断编号/);
      assert.ok(error.elapsedMs>=0);
      return true;
    });
    assert.equal(logs.mock.callCount(),1);
  });
}

test('model errors remain distinct from proxy errors and carry the backend trace without logging private data', async t => {
  const logs = t.mock.method(console,'warn',()=>{});
  const fetch = t.mock.method(globalThis,'fetch',async()=>({...response({error:{code:'ASSISTANT_MODEL_FORMAT_ERROR',
    message:'模型答案格式错误',request_id:'server-trace-123'}},502),headers:new Headers({'Content-Type':'application/json'})}));
  await assert.rejects(request('/handovers/private-record/assistant',{method:'POST',body:{question:'SECRET_QUESTION'}}), error => {
    assert.equal(error.code,'ASSISTANT_MODEL_FORMAT_ERROR');
    assert.equal(error.requestId,'server-trace-123');
    assert.match(error.message,/模型答案格式错误/);
    return true;
  });
  assert.ok(fetch.mock.calls[0].arguments[1].headers['X-OPS-Request-ID']);
  const logged=JSON.stringify(logs.mock.calls[0].arguments);
  assert.ok(!logged.includes('SECRET_QUESTION') && !logged.includes('private-record'));
});

test('a body read failure is not reported as a connection failure', async t => {
  t.mock.method(console,'warn',()=>{});
  t.mock.method(globalThis,'fetch',async()=>({ok:true,status:200,text:async()=>{throw new TypeError('SECRET_BODY');}}));
  await assert.rejects(request('/options'),error=>error.code==='RESPONSE_READ_ERROR' && !error.message.includes('SECRET_BODY'));
});
