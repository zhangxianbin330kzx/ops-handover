import {test} from 'node:test';
import assert from 'node:assert/strict';
import {useHandover} from '../src/composables/useHandover.js';

const settings={group_id:'100000000000000001',version:0,push_mode:'simulated',source:'default',updated_at:null};
const reminders={enabled:true,interval_minutes:15,version:0,updated_at:null,worker:{status:'not_started',last_seen_at:null}};
const collection={enabled:true,interval_minutes:15,version:0,updated_at:null,worker:{status:'unknown',last_seen_at:null}};
const retention={enabled:true,retention_days:14,version:0,updated_at:null,worker:{status:'unknown',last_seen_at:null},eligible_count:0,protected_count:0};
const options={today:'2026-10-29',default_handover:'morning',push_group:settings.group_id,push_mode:'simulated'};
function setup(t,handler) {
  const previous=Object.getOwnPropertyDescriptor(globalThis,'window');
  const calls=[],routes=[];
  Object.defineProperty(globalThis,'window',{configurable:true,value:{location:{hash:'#settings'},history:{replaceState:(_state,_title,route)=>routes.push(route)}}});
  t.after(()=>{if(previous)Object.defineProperty(globalThis,'window',previous);else delete globalThis.window;});
  t.mock.method(globalThis,'fetch',async(url,init)=>{
    const call={url,method:init.method,body:init.body?JSON.parse(init.body):undefined};calls.push(call);
    let value,status=200;
    if(url==='api/options')value=options;
    else if(url==='api/settings/push' && init.method==='GET')value=settings;
    else if(url==='api/settings/reminders' && init.method==='GET')value=reminders;
    else if(url==='api/settings/collection' && init.method==='GET')value=collection;
    else if(url==='api/settings/retention' && init.method==='GET')value=retention;
    else ({value,status=200}=await handler(call));
    return {ok:status<400,status,text:async()=>JSON.stringify(value)};
  });
  return {calls,routes};
}

test('opening push settings loads configuration without creating a handover or sending messages',async t=>{
  const {calls,routes}=setup(t,()=>{throw new Error('Unexpected write');});
  const state=useHandover();
  assert.equal(await state.initialize(),true);
  assert.equal(state.page.value,'settings');
  assert.equal(state.record.value,null);
  assert.deepEqual(state.pushSettings.value,settings);
  assert.deepEqual(state.reminderSettings.value,reminders);
  assert.deepEqual(state.collectionSettings.value,collection);
  assert.deepEqual(state.retentionSettings.value,retention);
  assert.deepEqual(calls.map(c=>[c.method,c.url]),[['GET','api/options'],['GET','api/settings/push'],['GET','api/settings/reminders'],['GET','api/settings/collection'],['GET','api/settings/retention']]);
  assert.equal(routes.at(-1),'#settings');
});

test('saving default group uses versioned settings only and refreshes the displayed default',async t=>{
  const {calls}=setup(t,call=>{
    assert.deepEqual(call,{url:'api/settings/push',method:'PUT',body:{group_id:'00123456789012345678',expected_version:0}});
    return {value:{...settings,group_id:'00123456789012345678',version:1,source:'saved'}};
  });
  const state=useHandover();await state.initialize();
  assert.equal(await state.savePushSettings({group_id:'00123456789012345678',expected_version:0}),true);
  assert.equal(state.options.value.push_group,'00123456789012345678');
  assert.equal(state.pushSettings.value.version,1);
  assert.match(state.info.value,/未发送/);
  assert.equal(calls.filter(c=>c.method!=='GET').length,1);
  assert.equal(calls.some(c=>c.url.includes('/deliveries/')),false);
});

test('a settings conflict retains the last known value and does not retry or overwrite newer settings',async t=>{
  const {calls}=setup(t,()=>({status:409,value:{error:{code:'STALE_SETTINGS',message:'配置已被其他页面更新，请重新读取'}}}));
  const state=useHandover();await state.initialize();
  assert.equal(await state.savePushSettings({group_id:'00987654321098765432',expected_version:0}),false);
  assert.deepEqual(state.pushSettings.value,settings);
  assert.equal(state.options.value.push_group,settings.group_id);
  assert.match(state.error.value,/重新读取/);
  assert.equal(calls.filter(c=>c.method==='PUT').length,1);
});

test('reminder settings save independently from the default group without sending or creating a handover',async t=>{
  const fields={enabled:true,interval_minutes:7,expected_version:0};
  const {calls}=setup(t,call=>{
    assert.deepEqual(call,{url:'api/settings/reminders',method:'PUT',body:fields});
    return {value:{...reminders,interval_minutes:7,version:1}};
  });
  const state=useHandover();await state.initialize();
  state.pushSettings.value={...settings,group_id:''};
  assert.equal(await state.saveReminderSettings(fields),true);
  assert.equal(state.reminderSettings.value.interval_minutes,7);
  assert.equal(state.reminderSettings.value.version,1);
  assert.equal(state.pushSettings.value.group_id,'');
  assert.equal(state.record.value,null);
  assert.match(state.info.value,/重新计时/);
  assert.equal(calls.filter(c=>c.method!=='GET').length,1);
  assert.equal(calls.some(c=>c.url.includes('/deliveries/')),false);
});

test('a reminder settings conflict keeps the saved interval and does not retry',async t=>{
  const {calls}=setup(t,()=>({status:409,value:{error:{code:'STALE_SETTINGS',message:'提醒配置已更新，请重新读取'}}}));
  const state=useHandover();await state.initialize();
  assert.equal(await state.saveReminderSettings({enabled:false,interval_minutes:30,expected_version:0}),false);
  assert.deepEqual(state.reminderSettings.value,reminders);
  assert.match(state.error.value,/重新读取/);
  assert.equal(state.info.value,'');
  assert.equal(calls.filter(c=>c.method==='PUT').length,1);
});

test('collection settings are versioned and do not collect or mutate a handover in the browser',async t=>{
  const fields={enabled:true,interval_minutes:7,expected_version:0};
  const {calls}=setup(t,call=>{
    assert.deepEqual(call,{url:'api/settings/collection',method:'PUT',body:fields});
    return {value:{...collection,interval_minutes:7,version:1}};
  });
  const state=useHandover();await state.initialize();
  assert.equal(await state.saveCollectionSettings(fields),true);
  assert.equal(state.collectionSettings.value.interval_minutes,7);
  assert.equal(state.record.value,null);
  assert.equal(calls.filter(call=>call.method!=='GET').length,1);
});

test('collection setting conflict leaves the saved value visible and does not retry',async t=>{
  const {calls}=setup(t,()=>({status:409,value:{error:{code:'STALE_SETTINGS',message:'采集配置已更新，请重新读取'}}}));
  const state=useHandover();await state.initialize();
  assert.equal(await state.saveCollectionSettings({enabled:false,interval_minutes:30,expected_version:0}),false);
  assert.deepEqual(state.collectionSettings.value,collection);
  assert.equal(calls.filter(call=>call.method==='PUT').length,1);
  assert.match(state.error.value,/重新读取/);
});

test('retention settings save only the reviewed period and do not issue a deletion request',async t=>{
  const fields={enabled:true,retention_days:30,expected_version:0};
  const {calls}=setup(t,call=>{
    assert.deepEqual(call,{url:'api/settings/retention',method:'PUT',body:fields});
    return {value:{...retention,retention_days:30,version:1}};
  });
  const state=useHandover();await state.initialize();
  assert.equal(await state.saveRetentionSettings(fields),true);
  assert.equal(state.retentionSettings.value.retention_days,30);
  assert.equal(state.record.value,null);
  assert.equal(calls.filter(call=>call.method!=='GET').length,1);
});

test('retention conflict keeps saved settings and does not repeat a potentially destructive configuration change',async t=>{
  const {calls}=setup(t,()=>({status:409,value:{error:{code:'STALE_SETTINGS',message:'保留设置已更新，请重新读取'}}}));
  const state=useHandover();await state.initialize();
  assert.equal(await state.saveRetentionSettings({enabled:true,retention_days:1,expected_version:0}),false);
  assert.deepEqual(state.retentionSettings.value,retention);
  assert.equal(calls.filter(call=>call.method==='PUT').length,1);
  assert.match(state.error.value,/重新读取/);
});
