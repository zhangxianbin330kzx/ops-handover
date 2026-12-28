import {test} from 'node:test';
import assert from 'node:assert/strict';
import D from '../src/domain/ops-data.js';
import {imageSummary, modelFromRecord, renderImage} from '../src/domain/handover.js';

function record(mode='production') {
  const source=mode==='demo'?'sample':'upstream';
  return {runtime_mode:mode,handover:'morning',revision:1,picks:{},manuals:[],snapshot:{
    runtime_mode:mode,source,fetched_at:'2026-10-29T00:00:00Z',raw:{inspection:[],alerts:[],todos:[]},
    requests:['inspection','alerts','todos','duty'].map(key=>({key,source,status:'ok'})),
  }};
}
const envelope = data => ({status:'ok',source:'upstream',data});

test('room positions are independent of source order and percentage in the dashboard and brief', () => {
  const saved=record();
  const flows=[
    [{room:'MP',percent:13.72},{room:'DB',percent:86.28}],
    [{room:'BJ-NFX',percent:100},{room:'BJ-DB',percent:0}],
    [{room:'BJ-MP',percent:null},{room:'BJ-NFX',percent:30},{room:'BJ-DB',percent:70}],
    [{room:'DB',percent:77.75},{room:'mp',percent:22.25}],
  ];
  const expected=[[flows[0][1],flows[0][0]],[flows[1][1],flows[1][0]],
    [flows[2][2],flows[2][1],flows[2][0]],flows[3]];
  saved.snapshot.supplemental={online:envelope(flows.map((rooms,i)=>({code:'SYS'+i,flows:rooms})))};
  const before=structuredClone(saved);
  for (const online of [D.supplementalFromRecord(saved).online, imageSummary(saved).online]) {
    assert.deepEqual(online.data.map(row=>row.flows),expected);
  }
  assert.deepEqual(saved,before);
});

test('named rooms retain order, reported percentages and switch-only systems', () => {
  const saved=record();
  const data=[
    {code:'SVC-01',name:'示例服务一',autoSwitch:false,flows:[
      {room:'ROOM-NORTH',percent:43.25},{room:'ROOM-WEST',percent:0},{room:'ROOM-OTHER',percent:null},
    ]},
    {code:'SVC-SWITCH',name:'示例开关服务',autoSwitch:true,flows:[]},
    {code:'SVC-SINGLE',name:'单房',autoSwitch:null,flows:[{room:'ROOM-SINGLE',percent:17.5}]},
  ];
  saved.snapshot.supplemental={online:envelope(data)};
  const before=structuredClone(saved), online=imageSummary(saved).online;
  assert.equal(online.status,'ok');
  assert.deepEqual(online.data,data);
  assert.equal(D.formatPercent(online.data[0].flows[1].percent),'0%');
  assert.equal(D.formatPercent(online.data[0].flows[2].percent),'未提供');
  assert.equal(D.flowAvailable(online.data[2]),false);
  assert.equal(D.flowAvailable({flows:[{percent:0},{percent:50},{percent:50}]}),true);
  assert.deepEqual(saved,before);
});

test('a historical row maps only the legacy fields present; explicit flows take precedence', () => {
  const saved=record();
  saved.snapshot.supplemental={online:envelope([
    {code:'OLD',name:'旧快照',west:0,autoSwitch:null},
    {code:'SVC-SWITCH',name:'示例开关服务',east:40,west:60,flows:[],autoSwitch:false},
  ])};
  const [legacy,current]=D.supplementalFromRecord(saved).online.data;
  assert.deepEqual(legacy.flows,[{room:'机房B',percent:0}]);
  assert.equal(legacy.west,0);
  assert.ok(!('east' in legacy));
  assert.deepEqual(current.flows,[]);
  assert.ok(!('east' in current) && !('west' in current));
});

test('traffic totals allow 0.01 percentage points of rounding without accepting missing data', () => {
  for (const total of [99.99,100,100.01]) {
    assert.equal(D.flowAvailable({flows:[{percent:50},{percent:total-50}]}),true,String(total));
  }
  for (const total of [99.989,100.011]) {
    assert.equal(D.flowAvailable({flows:[{percent:50},{percent:total-50}]}),false,String(total));
  }
  assert.equal(D.flowAvailable({flows:[{percent:100},{percent:null}]}),false);
  assert.equal(D.flowAvailable({flows:[]}),false);
});

test('invalid named room payloads are errors, without a fabricated normal percentage', () => {
  for(const flows of [null,{},[null],[{room:'',percent:0}],[{room:'A',percent:0},{room:' A ',percent:100}],
    [{room:'A'}],[{room:'A',percent:'0'}],[{room:'A',percent:false}],[{room:'A',percent:-1}],[{room:'A',percent:101}]]){
    const saved=record();
    saved.snapshot.supplemental={online:envelope([{code:'SVC-SWITCH',name:'示例开关服务',autoSwitch:true,flows}])};
    const online=D.supplementalFromRecord(saved).online;
    assert.equal(online.status,'error');
    assert.equal(online.data,null);
  }
});

test('production without supplemental sources stays unavailable without fabricated traffic or successful batches', () => {
  const saved=record(), summary=imageSummary(saved);
  assert.equal(summary.online.status,'unconfigured');
  assert.equal(summary.batch.status,'unconfigured');
  assert.equal(summary.online.data,null);
  assert.equal(summary.batch.data,null);
  assert.doesNotMatch(JSON.stringify(summary),/重跑成功|失败批次 0/);
  assert.match(summary.footer,/缺失信息待核实/);
});

test('configured empty supplemental payloads are no-data, not zero or normal', () => {
  const saved=record();
  saved.snapshot.supplemental={online:envelope([]),batch:envelope({summary:'',details:[]})};
  const summary=imageSummary(saved);
  assert.equal(summary.online.status,'no_data');
  assert.equal(summary.batch.status,'no_data');
  assert.equal(summary.online.data,null);
  assert.equal(summary.batch.data,null);
});

test('partial flow fields stay unknown, explicit zero and false remain meaningful', () => {
  const saved=record();
  saved.snapshot.supplemental={
    online:envelope([{code:'UNKNOWN',name:'未知比例',east:null,west:19,autoSwitch:null},{code:'ZERO',name:'明确数值',east:0,west:100,autoSwitch:false}]),
    batch:envelope({summary:'接口提供的处理结论',details:['待核对一项']}),
  };
  const before=structuredClone(saved), summary=imageSummary(saved), [unknown,explicit]=summary.online.data;
  assert.equal(unknown.east,null);
  assert.equal(unknown.autoSwitch,null);
  assert.equal(D.formatPercent(unknown.east),'未提供');
  assert.equal(D.flowAvailable(unknown),false);
  assert.equal(D.switchState(unknown.autoSwitch).kind,'unknown');
  assert.equal(D.flowAvailable(explicit),true);
  assert.equal(D.formatPercent(explicit.east),'0%');
  assert.equal(D.switchState(explicit.autoSwitch).kind,'bad');
  assert.deepEqual(summary.batch.data,{summary:'接口提供的处理结论',details:['待核对一项']});
  assert.deepEqual(summary.online,modelFromRecord(saved).supplemental.online);
  assert.deepEqual(saved,before);
});

test('invalid numeric and switch fields are never coerced into valid measurements', () => {
  const saved=record();
  saved.snapshot.supplemental={online:envelope([{code:'INVALID',name:'非法值',east:'0',west:101,autoSwitch:'false'}])};
  const [row]=imageSummary(saved).online.data;
  assert.equal(row.east,null);
  assert.equal(row.west,null);
  assert.equal(row.autoSwitch,null);
  assert.equal(D.flowAvailable({east:20,west:30}),false);
  assert.equal(D.flowAvailable({east:0,west:0}),false);
});

test('production rejects sample data in both core and supplemental sources', () => {
  const saved=record();
  saved.snapshot.raw.alerts=[{status:'DEMO-ALERT'}];
  saved.snapshot.requests.find(row=>row.key==='alerts').source='sample';
  saved.snapshot.supplemental={online:{...envelope([{code:'DEMO-ONLY',east:65.0,west:35.0}]),source:'sample'},batch:{...envelope({summary:'DEMO-BATCH',details:[]}),source:'sample'}};
  const model=modelFromRecord(saved), summary=imageSummary(saved);
  assert.deepEqual(model.alerts,[]);
  assert.equal(summary.alerts.count,null);
  assert.equal(summary.online.status,'error');
  assert.equal(summary.batch.status,'error');
  assert.doesNotMatch(JSON.stringify(summary),/DEMO-ONLY|DEMO-BATCH|DEMO-ALERT/);
});

test('missing and unknown core source states remain distinct from a confirmed empty result', () => {
  for (const status of ['unconfigured','no_data','error','unexpected']) {
    const saved=record();
    saved.snapshot.requests.find(row=>row.key==='inspection').status=status;
    const summary=imageSummary(saved);
    assert.equal(summary.inspection.count,null);
    assert.doesNotMatch(summary.inspection.message,/巡检正常/);
  }
  const saved=record();
  saved.snapshot.requests=[];
  assert.equal(imageSummary(saved).inspection.count,null);
  assert.equal(imageSummary(record()).inspection.count,0);
  assert.equal(imageSummary(record()).inspection.message,'北极星巡检正常');
});

test('record and snapshot modes determine saved identity without a current-options fallback', () => {
  const demo=record('demo');
  demo.snapshot.supplemental={online:{...envelope([{code:'SAVED-DEMO',east:80,west:20,autoSwitch:null}]),source:'sample'}};
  assert.match(imageSummary(demo).sourceLabel,/演示模式.*演示样例/);
  assert.equal(imageSummary(demo).online.data[0].code,'SAVED-DEMO');
  const missing=record('demo');
  delete missing.runtime_mode;delete missing.snapshot.runtime_mode;
  assert.equal(D.modeFromRecord(missing),'unknown');
  assert.equal(imageSummary(missing).inspection.count,null);
});

test('PNG consumes the same unavailable and partial supplemental states as the view model', t => {
  const previous=Object.getOwnPropertyDescriptor(globalThis,'document'), lines=[];
  Object.defineProperty(globalThis,'document',{configurable:true,value:{createElement:()=>({
    getContext:()=>({measureText:value=>({width:[...value].length*7}),fillRect(){},beginPath(){},roundRect(){},fill(){},fillText:value=>lines.push(value)}),
    toDataURL:()=>'data:image/png;test',
  })}});
  t.after(()=>{if(previous)Object.defineProperty(globalThis,'document',previous);else delete globalThis.document;});
  renderImage(record());
  assert.match(lines.join('\n'), /交易流量监控\n数据待核实\n批次监控\n数据待核实/);
  assert.doesNotMatch(lines.join('\n'), /来源未接入|接口/);
  assert.doesNotMatch(lines.join('\n'),/失败批次 0/);
  lines.length=0;
  const partial=record();
  partial.snapshot.supplemental={online:envelope([{code:'PARTIAL',name:'部分数据',east:null,west:100,autoSwitch:null}])};
  renderImage(partial);
  assert.doesNotMatch(lines.join('\n'), /正式接口|来源未接入|已获取|接口 \d+ 条/);
  assert.ok(lines.some(line=>line.includes('机房A 未提供')));
  assert.ok(lines.includes('未提供'));
  lines.length=0;
  partial.snapshot.supplemental.online=envelope(Array.from({length:5},(_,index)=>({code:'SYSTEM-'+index,name:'联机系统'+index,east:40,west:60,autoSwitch:null})));
  renderImage(partial);
  assert.ok(lines.some(line=>line.includes('5 个系统')));
  for(let index=0;index<5;index++)assert.ok(lines.includes('SYSTEM-'+index));
  assert.doesNotMatch(lines.join('\n'),/展示前 4/);
  lines.length=0;
  partial.snapshot.supplemental.alert_events=envelope([1,2,3].map(i=>({eventId:'same',
    summary_line:'摘要'+i,eventContent:'STRIPPED-LONG-TITLE',eventRectification:'正文不进图片'})));
  partial.snapshot.supplemental.maintenance=envelope([]);
  renderImage(partial);
  assert.ok(lines.includes('本次无维护通告'));
  assert.ok(lines.includes('生产事件 · 3 条') && lines.includes('摘要1') && lines.includes('摘要2'));
  assert.ok(lines.includes('另有 1 条，见平台。'));
  assert.doesNotMatch(lines.join('\n'),/摘要3|STRIPPED-LONG-TITLE|正文不进图片/);
  lines.length=0;
  const eventLines=['事件单号：INC-TEST-1｜发生时间：2026-10-30 17:06:17',
    '事件类型：故障告警｜系统：DASP｜状态：事件恢复'];
  partial.snapshot.supplemental.alert_events=envelope([1,2,3].map(i=>({jiraKey:'INC-TEST-'+i,summary_line:'DETAIL-ONLY-CARD',
    summary:'DETAIL-ONLY-SUMMARY',eventSource:'DETAIL-ONLY-SOURCE','ip/microservice':'DETAIL-ONLY-HOST',
    push_lines:[eventLines[0].replace('INC-TEST-1','INC-TEST-'+i), eventLines[1], '描述：旧快照的事件描述。']})));
  renderImage(partial);
  for(const line of eventLines) assert.ok(lines.includes(line));
  assert.ok(lines.includes('另有 1 条，见平台。'));
  assert.doesNotMatch(lines.join('\n'),/DETAIL-ONLY|INC-TEST-3|描述：|旧快照的事件描述/);
  lines.length=0;
  partial.handover='evening';
  partial.snapshot.supplemental.rights=envelope({orders:[{id:'rights-1',number:'ORDER-123'}],systems:{A:3,B:2,C:0}});
  renderImage(partial);
  assert.ok(lines.includes('高权工单'));
  assert.ok(lines.includes('高权工单 1 个 · 权限申请涉及 2 个系统'));
  assert.ok(lines.includes('Ax3、Bx2、Cx0'));
  assert.ok(!lines.includes('ORDER-123'));
  partial.snapshot.supplemental.rights.data.systems=null;
  assert.equal(D.supplementalFromRecord(partial).rights.status,'error');

});
