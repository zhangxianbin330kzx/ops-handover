import {test} from 'node:test';
import assert from 'node:assert/strict';
import {shiftOverview,focusList,reasonGroups} from '../src/domain/shift-overview.js';
function record(){
  const keys=['inspection','alerts','changes','todos','duty'];
  return {runtime_mode:'demo',handover:'morning',people:{incoming:{kind:'ok'},outgoing:{kind:'ok'}},
    snapshot:{requests:keys.map(key=>({key,status:'ok',source:'sample'}))},
    summary:{groups:Object.fromEntries(keys.map(key=>[key,{record_total:0,request_status:'ok'}]))},
    change_board:{totals:{unfinished_count:9},buckets:{risk_blocked:7}}};
}
test('Failure must not render zero records or use stale change stats',()=>{
  const r=record();
  r.snapshot.requests[2].status='error';
  r.summary.groups.todos.request_status='error';
  const model=shiftOverview(r,{});
  assert.equal(model.count('todos'),null);
  assert.equal(model.count('inspection'),0);
  assert.equal(model.changes,null);
});
test('Legacy morning records have no change tile',()=>{
  const r=record();delete r.summary.groups.changes;
  assert.ok(!shiftOverview(r,{}).metrics.some(m=>m.key==='changes'));
});
test('Risks are informational and remain separate from required entries',()=>{
  const r=record();r.operational_controls={active_silences:1,overdue_silences:1};
  const items=[{group:'batch',system:'PAY'},{group:'batch',system:'ACT'},{group:'inspection',title:'API'}];
  const model=shiftOverview(r,{});
  const rows=focusList(r,model,items,[],true);
  assert.deepEqual(reasonGroups(items).map(row=>row.count),[2,1]);
  assert.deepEqual(rows.filter(row=>row.required).map(row=>row.value),['batch','inspection']);
  assert.equal(rows.find(row=>row.key==='risk').value,'risk_blocked');
  assert.equal(rows.find(row=>row.key==='silence').required,false);
  assert.ok(!focusList(r,model,items,[],false).some(row=>row.required));
});
