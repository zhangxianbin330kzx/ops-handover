import {test} from 'node:test';
import assert from 'node:assert/strict';
import {effectScope, nextTick, ref} from 'vue';
import {reminderContactError, reminderCountdown, reminderMinutes, reminderWorkerText} from '../src/domain/reminders.js';
import {useReminderStatus} from '../src/composables/useReminderStatus.js';

test('reminder interval requires whole minutes in the supported range',()=>{
  for(const value of [1,15,1440,'1',' 15 ','1440'])assert.equal(reminderMinutes(value),Number(value));
  for(const value of ['',0,1441,1.5,'1.5','1e2',NaN,Infinity,true,null,undefined,[],{}])assert.equal(reminderMinutes(value),null);
});

test('a fixed contact is either absent or a complete name and mobile pair',()=>{
  for(const pair of [['',''],['  ',' '],['值班主管','15500000099'],['值班主管',' +8615500000099 ']])assert.equal(reminderContactError(...pair),'');
  for(const pair of [['某人',''],['','123'],['某人','@all'],['某人','123 456'],['某人','１２３'],['某\n人','123'],['某'.repeat(61),'123']])assert.notEqual(reminderContactError(...pair),'');
});

test('timer display does not claim sending when due and worker failures stay visible',()=>{
  const due='2026-10-30T15:15:00+08:00',now=Date.parse('2026-10-30T15:00:00+08:00');
  assert.equal(reminderCountdown(due,now),'15 分 00 秒后');
  assert.equal(reminderCountdown(due,now+15*60000),'等待后台处理');
  assert.equal(reminderCountdown('invalid',now),'时间待核实');
  assert.equal(reminderWorkerText({status:'running'}),'未确认提醒任务：在线');
  assert.equal(reminderWorkerText({status:'not_started'}),'未确认提醒任务：未收到运行状态');
  assert.equal(reminderWorkerText({status:'stale'}),'未确认提醒任务：运行状态更新超时');
  assert.equal(reminderWorkerText(null),'未确认提醒任务：状态待核实');
});

const saved={state:'waiting',interval_minutes:15,next_due_at:'2026-10-30T15:15:00+08:00',sent_count:0,last_sent_at:null,error:null,worker:{status:'running',last_seen_at:'2026-10-30T15:00:00+08:00'}};
const response=value=>({ok:true,status:200,text:async()=>JSON.stringify(value)});
const settle=()=>new Promise(resolve=>setImmediate(resolve));

function state(t,handler,initialBusy=false) {
  const record=ref({id:'first',revision:1,round:1,phase:'PENDING_CONFIRM',version:5,notes:{draft:'保持批注'}}),busy=ref(initialBusy);
  const timers=[],cleared=[],calls=[];
  t.mock.method(globalThis,'setInterval',(callback,ms)=>{timers.push({callback,ms});return timers.length;});
  t.mock.method(globalThis,'clearInterval',id=>cleared.push(id));
  t.mock.method(globalThis,'fetch',(url,init)=>{calls.push({url,method:init.method});return handler(url,init,calls);});
  const effects=effectScope(),value=effects.run(()=>useReminderStatus(record,busy));
  t.after(()=>effects.stop());
  return {...value,record,busy,timers,cleared,calls,effects};
}

test('polling only reads reminder status and leaves checks, notes and record versions untouched',async t=>{
  const value=state(t,async()=>response(saved));
  await settle();
  assert.deepEqual(value.status.value,saved);
  assert.equal(value.timers[0].ms,15000);
  value.record.value={...value.record.value,version:6};
  await nextTick();
  assert.equal(value.calls.length,1);
  await value.timers[0].callback();
  assert.equal(value.calls.length,2);
  assert.deepEqual(value.calls,[{url:'api/handovers/first/reminder',method:'GET'},{url:'api/handovers/first/reminder',method:'GET'}]);
  assert.equal(value.record.value.version,6);
  assert.deepEqual(value.record.value.notes,{draft:'保持批注'});
  value.busy.value=true;
  await value.timers[0].callback();
  assert.equal(value.calls.length,2);
  value.busy.value=false;
  value.record.value={...value.record.value,phase:'CONFIRMED'};
  await settle();
  assert.equal(value.calls.length,3);
  await value.timers[0].callback();
  assert.equal(value.calls.length,3);
  value.effects.stop();
  assert.deepEqual(value.cleared,[1]);
});

test('initial read waits for a business mutation to finish',async t=>{
  const value=state(t,async()=>response(saved),true);
  assert.equal(value.calls.length,0);
  value.busy.value=false;
  await settle();
  assert.equal(value.calls.length,1);
  assert.deepEqual(value.status.value,saved);
});

test('an old request cannot replace a different handover or update after disposal',async t=>{
  const pending=[];
  const value=state(t,()=>new Promise(resolve=>pending.push(resolve)));
  value.record.value={...value.record.value,id:'second'};
  await nextTick();
  assert.equal(value.calls.length,2);
  pending[1](response({...saved,sent_count:2}));
  await settle();
  pending[0](response({...saved,sent_count:99}));
  await settle();
  assert.equal(value.status.value.sent_count,2);
  const finalRead=value.refresh();
  value.effects.stop();
  pending[2](response({...saved,sent_count:100}));
  await finalRead;
  assert.equal(value.status.value.sent_count,2);
});

test('a failed status refresh retains the last reading and reports failure without claiming success',async t=>{
  let fail=false;
  const value=state(t,async()=>{
    if(fail)throw new Error('offline');
    return response(saved);
  });
  await settle();
  fail=true;
  assert.equal(await value.refresh(),false);
  assert.deepEqual(value.status.value,saved);
  assert.match(value.error.value,/浏览器连接 OPS 接口失败/);
  assert.equal(value.loading.value,false);
});
