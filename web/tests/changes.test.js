import {test} from 'node:test';
import assert from 'node:assert/strict';
import {automationLabel, durationLabel, durationDescription, executionMode} from '../src/domain/changes.js';
import {imageSummary, itemRows} from '../src/domain/handover.js';

test('execution type and minute duration distinguish missing, zero, invalid and real values', () => {
  assert.deepEqual(executionMode('AUTO'), {key:'AUTO',label:'自动',tone:'auto'});
  assert.equal(executionMode('MANUAL').label,'手动');
  assert.equal(executionMode(null).key,'UNKNOWN');
  assert.equal(executionMode('UNRECOGNIZED').key,'UNKNOWN');
  for (const value of [null,undefined,'']) assert.equal(durationLabel(value),'未提供');
  for (const value of [false,NaN,Infinity,-1,'invalid',' ']) assert.equal(durationLabel(value),'待核实');
  assert.equal(durationLabel(0),'0 分钟');
  assert.equal(durationLabel('1.5'),'1.5 分钟');
  assert.equal(durationDescription(90),'90 分钟（1 小时 30 分钟）');
  assert.equal(durationDescription('120'),'120 分钟（2 小时）');
});

test('automation display uses the server percentage and names unknown types without calling them manual', () => {
  assert.equal(automationLabel({totalCount:32,autoCount:1,unknownModeCount:0,autoPercent:3.12}),'3.12%');
  assert.equal(automationLabel({totalCount:3,unknownModeCount:1,autoPercent:33.33}),'33.33%（1 条类型未提供）');
  assert.equal(automationLabel({totalCount:2,unknownModeCount:2,autoPercent:0}),'待核实');
  assert.equal(automationLabel({totalCount:1,unknownModeCount:0,autoPercent:0}),'0%');
  assert.equal(automationLabel({totalCount:0,unknownModeCount:0,autoPercent:null}),'—');
  assert.equal(automationLabel(undefined),'待核实');
});

test('image summary carries the same canonical group statistics as the server, including rounding', () => {
  const keys=['preAuditList','todoCountList','doingList','finishedList','elseList'];
  const changes=Object.fromEntries(keys.map(key=>[key,[]]));
  changes.todoCountList=Array.from({length:32},(_,i)=>({orderId:'TEST-'+i,mode:i?'MANUAL':'AUTO',total_cost:0}));
  changes.autoStats={todoCountList:{autoPercent:100}};
  const saved={handover:'evening',handover_date:'2026-11-05',manuals:[],picks:{},
    change_groups:[{key:'todoCountList',totalCount:32,autoCount:1,manualCount:31,unknownModeCount:0,autoPercent:3.12}],
    snapshot:{raw:{changes,inspection:[],alerts:[],todos:[]},runtime_mode:'demo',requests:['inspection','alerts','changes','todos'].map(key=>({key,status:'ok',source:'sample'}))}};
  const brief=imageSummary(saved);
  const group=brief.changes.groups.find(group=>group.label==='待实施');
  assert.equal(group.count,32);
  assert.equal(group.stats.autoPercent,3.12);
  delete saved.change_groups;
  assert.equal(imageSummary(saved).changes.groups[1].stats,undefined);
});

test('historical full report keeps new cost fields and missing-basic information visible', () => {
  const model={changes:[{orderId:'COST-ONLY',group:'其他',system:'SYS',orderStatus:'执行中',mode:'AUTO',total_cost:0,basic_info_missing:true}]};
  const [row]=itemRows(model,[],'changes');
  assert.equal(new Map(row.fields).get('预计总耗时'),'0 分钟');
  assert.equal(new Map(row.fields).get('执行类型'),'自动');
  assert.match(row.body,/基本信息缺失/);
});

test('the change report keeps the upstream title separate from the order number and mode', () => {
  const order={orderId:'TEST-001',title:'  示例维护_AUTO  ',mode:'MANUAL'};
  const [row]=itemRows({changes:[order]},[],'changes');
  assert.equal(row.title,'TEST-001');
  const fields=new Map(row.fields);
  assert.equal(fields.get('变更标题'),'示例维护_AUTO');
  assert.equal(fields.get('执行类型'),'手动');
  for(const title of [undefined,null,'   ']){
    const [old]=itemRows({changes:[{...order,title}]},[],'changes');
    assert.equal(new Map(old.fields).has('变更标题'),false);
  }
});
