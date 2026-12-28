import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {compileScript, parse} from '@vue/compiler-sfc';
import {createRenderer, h} from 'vue';
import {renderToString} from 'vue/server-renderer';

function componentUrl(name, inlineTemplate=true) {
  const file=new URL('../src/components/'+name+'.vue',import.meta.url);
  const {descriptor}=parse(readFileSync(file,'utf8'));
  const code=compileScript(descriptor,{id:'workbench-'+name,inlineTemplate}).content
    .replace(/import \{ElOption, ElSelect\} from [^;]+;/,"const ElOption={}, ElSelect={};")
    .replace(/import '[^']+\/style\/css\.mjs';/g,'')
    .replace(/from ['"]([^'"]+)['"]/g,(_,path)=>'from '+JSON.stringify(path.endsWith('.vue')
      ? componentUrl(path.split('/').at(-1).replace('.vue',''))
      : path.startsWith('.') ? new URL(path,file).href : import.meta.resolve(path)));
  return 'data:text/javascript;base64,'+Buffer.from(code).toString('base64');
}
const TrafficMatrix=(await import(componentUrl('TrafficMatrix'))).default;
const Overview=(await import(componentUrl('OverviewCards'))).default;
const ModuleDetails=(await import(componentUrl('ModuleDetails'))).default;
const RoleSetup=(await import(componentUrl('RolePair',false))).default;

test('full change report retains a numeric zero status as a neutral label', async () => {
  const model={changes:[{orderId:'TEST-0',orderStatus:0}],groups:[],errors:[]};
  const html=await renderToString(h(ModuleDetails,{model,module:'changes',manuals:[]}));
  assert.match(html,/class="status-chip neutral">0<\/span>/);
});

test('the traffic matrix retains arbitrary rooms, zero and unknown ratios without editable switches',async()=>{
  const html=await renderToString(h(TrafficMatrix,{rows:[
    {code:'THREE',name:'三机房',autoSwitch:false,flows:[{room:'一',percent:0},{room:'二',percent:75},{room:'三',percent:null}]},
    {code:'EMPTY',name:'空来源',autoSwitch:null,flows:[]},
  ]}));
  for(const label of ['三机房','0%','75%','未提供','未返回机房流量','关闭','只读'])assert.ok(html.includes(label),label);
  assert.match(html,/占比待核实/);
  assert.doesNotMatch(html,/class="flow-segment"/);
  assert.doesNotMatch(html,/<button|role="switch"/);
});

test('three rooms with positive traffic automatically render three distinct colors and three equal room columns',async()=>{
  const html=await renderToString(h(TrafficMatrix,{rows:[
    {code:'CORE3',name:'三活核心系统',autoSwitch:true,flows:[{room:'机房A',percent:50},{room:'机房B',percent:30},{room:'机房C',percent:20}]},
  ]}));
  assert.match(html,/three-room-active/);
  assert.match(html,/三机房分流/);
  assert.match(html,/flow-labels tripled/);
  assert.ok(html.includes('#2e6fd1') && html.includes('#28a37e') && html.includes('#e08a2c'));
  assert.equal([...html.matchAll(/class="flow-segment"/g)].length,3);
});

function record(shift='N') {
  const keys=['inspection','alerts','todos',...(shift==='N'?[]:['changes','rights'])];
  const group={record_total:0,request_status:'ok',status_counts:{},level_counts:{},systems:[],preview:[]};
  const source={status:'ok',source:'sample',data:[]};
  return {runtime_mode:'demo',summary:{groups:Object.fromEntries([...keys,'maintenance','alert_events'].map(key=>[key,{...group}]))},
    snapshot:{runtime_mode:'demo',requests:keys.map(key=>({key,status:'ok',source:'sample'})),supplemental:{
      online:{...source,data:[{code:'A',name:'系统 A',autoSwitch:true,flows:[{room:'R',percent:100}]}]},
      batch:{...source,data:{summary:'历史批次摘要',details:[]}},
      maintenance:source,alert_events:source,...(shift==='N'?{}:{rights:{...source,data:{orders:[],systems:{}}}}),
    }},exception_items:[]};
}

test('monitoring and handover groups keep empty, unavailable and shift-specific modules distinct',async()=>{
  const morning=record(),html=await renderToString(h(Overview,{record:morning,shift:'N',editable:true}));
  const split=html.indexOf('aria-labelledby="handover-title"');
  assert.ok(html.slice(0,split).includes('北极星巡检'));
  assert.ok(html.slice(split).includes('当前待办'));assert.ok(html.slice(split).includes('本次无维护通告'));
  assert.doesNotMatch(html,/高权工单|变更交接/);
  assert.deepEqual([...html.matchAll(/data-module="([^"]+)"/g)].map(match=>match[1]).filter(key=>['maintenance','alert_events','todos','changes','rights'].includes(key)),['maintenance','alert_events','todos']);
  const evening=await renderToString(h(Overview,{record:record('D'),shift:'D',editable:false}));
  assert.deepEqual([...evening.matchAll(/data-module="([^"]+)"/g)].map(match=>match[1]).filter(key=>['maintenance','alert_events','todos','changes','rights'].includes(key)),['maintenance','alert_events','todos','changes','rights']);
  assert.match(evening,/高权工单/);assert.match(evening,/变更/);
  morning.snapshot.requests[0].status='error';morning.snapshot.requests[0].message='巡检接口失败';
  morning.snapshot.supplemental.online={status:'unconfigured',message:'接口未接入，待核实',source:null};
  const unavailable=await renderToString(h(Overview,{record:morning,shift:'N'}));
  assert.match(unavailable,/巡检接口失败/);assert.match(unavailable,/接口未接入，待核实/);
  assert.doesNotMatch(unavailable,/本次巡检正常|<meter/);
});

function mountRole(t) {
  const previous=Object.getOwnPropertyDescriptor(globalThis,'document');
  const listeners=new Map();
  const doc={activeElement:null,addEventListener:(name,fn)=>listeners.set(name,fn),removeEventListener:name=>listeners.delete(name)};
  Object.defineProperty(globalThis,'document',{configurable:true,value:doc});
  let api;
  const Component={...RoleSetup,setup(props,ctx){api=RoleSetup.setup(props,ctx);return ()=>null;}};
  const renderer=createRenderer({createComment:()=>({}),createText:()=>({}),createElement:()=>({}),insert:()=>{},remove:()=>{},setText:()=>{},setElementText:()=>{},patchProp:()=>{},parentNode:()=>null,nextSibling:()=>null});
  const container={};renderer.render(h(Component,{model:{duty:{status:'error'}},editable:false}),container);
  const inside={};api.root.value={contains:node=>node===inside};
  const unmount=()=>renderer.render(null,container);
  t.after(()=>{unmount();if(previous)Object.defineProperty(globalThis,'document',previous);else delete globalThis.document;});
  return {api,doc,listeners,inside,unmount};
}

test('personnel hover, pinned click, keyboard dismissal and outside click share one disclosure state',async t=>{
  const {api,doc,listeners,inside,unmount}=mountRole(t);
  api.enter({pointerType:'touch'});assert.equal(api.open.value,false);
  api.enter({pointerType:'mouse'});assert.equal(api.open.value,true);
  api.leave();await new Promise(resolve=>setTimeout(resolve,200));assert.equal(api.open.value,false);
  api.show();doc.activeElement=inside;api.leave();await new Promise(resolve=>setTimeout(resolve,200));assert.equal(api.open.value,true,'keyboard focus keeps the panel open');
  doc.activeElement=null;api.toggle();api.leave();await new Promise(resolve=>setTimeout(resolve,200));assert.equal(api.open.value,true,'click pins the panel');
  listeners.get('pointerdown')({target:inside});assert.equal(api.open.value,true);
  listeners.get('pointerdown')({target:{}});assert.equal(api.open.value,false);
  let focused=false;api.trigger.value={focus(){focused=true;api.show();}};
  api.show();api.close(true);assert.equal(focused,true);assert.equal(api.open.value,false,'Escape must not reopen on restored focus');
  api.show();api.blur({relatedTarget:inside});assert.equal(api.open.value,true);
  api.blur({relatedTarget:null});assert.equal(api.open.value,false);
  unmount();assert.equal(listeners.size,0);
});

test('evening summaries preserve totals and automation while empty or failed modules stay explicit',async()=>{
  const value=record('D');
  value.snapshot.supplemental.rights.data={orders:[{id:'1',number:'R1'},{id:'2',number:'R2'}],systems:{ACT:2,AUTH:1}};
  value.snapshot.supplemental.maintenance={status:'ok',source:'sample',row_count:42,data:[{summary_line:'维护示例',preview_title:'维护摘要'}]};
  value.summary.groups.changes.record_total=5;
  value.change_groups=[{key:'preAuditList',label:'预审 / 审批',totalCount:3,autoPercent:66.67,unknownModeCount:0},{key:'todoCountList',label:'待实施',totalCount:2,autoPercent:null,unknownModeCount:2}];
  const full=await renderToString(h(Overview,{record:value,shift:'D',editable:true}));
  for(const label of ['共 42 条','共 2 单','共 5 条','66.67%','待核实','维护摘要'])assert.ok(full.includes(label),label);
  const empty=await renderToString(h(Overview,{record:record('D'),shift:'D',editable:true}));
  for(const label of ['本次无待办事项','本次无生产事件','本次无变更记录','本次无高权工单','本次无维护通告'])assert.ok(empty.includes(label),label);
  value.snapshot.supplemental.rights={status:'error',source:'sample',message:'高权接口获取失败'};
  const failed=await renderToString(h(Overview,{record:value,shift:'D',editable:true}));
  assert.match(failed,/高权接口获取失败/);assert.doesNotMatch(failed,/本次无高权工单/);
});

test('flow segments use each supplied room percentage without inventing a remainder',async()=>{
  const html=await renderToString(h(TrafficMatrix,{rows:[
    {code:'THREE',name:'三机房',autoSwitch:true,flows:[{room:'BJ-DB',percent:0},{room:'BJ-NFX',percent:75},{room:'BJ-MP',percent:25}]},
    {code:'INVALID',name:'合计待核实',autoSwitch:null,flows:[{room:'ROOM-A',percent:60},{room:'ROOM-B',percent:20}]},
  ]}));
  for(const label of ['BJ-DB','BJ-NFX','BJ-MP','0%','75%','25%','ROOM-A','ROOM-B','60%','20%','占比待核实'])assert.ok(html.includes(label),label);
  assert.equal((html.match(/class="flow-segment"/g)||[]).length,3);
  for(const width of ['width:0%','width:75%','width:25%'])assert.ok(html.includes(width),width);
  assert.doesNotMatch(html,/40%|width:60%|width:20%/);
});

test('reason progress uses the existing validation and never claims handover eligibility',async()=>{
  const value=record('D');value.phase='DRAFT';
  value.exception_items=[{id:'1',group:'inspection',reason:'已处理'},{id:'2',group:'batch',reason:'上游文件延迟，已手工补跑 ACT 批次，结果待核实'}];
  const html=await renderToString(h(Overview,{record:value,shift:'D',editable:true}));
  assert.match(html,/1 \/ 2/);assert.match(html,/1 项待完善/);assert.doesNotMatch(html,/可以交班|交班条件已满足/);
  value.exception_gate_active=false;
  const inactive=await renderToString(h(Overview,{record:value,shift:'D',editable:true}));
  assert.doesNotMatch(inactive,/aria-label="异常原因填写进度"/);
});

test('traffic room labels omit city prefixes while preserving full identifiers and room suffixes',async()=>{
  const html=await renderToString(h(TrafficMatrix,{rows:[{code:'A',name:'房名',autoSwitch:true,flows:[{room:'BJ-DB',percent:40},{room:'BJ-NFX',percent:30},{room:'SH-DC-1',percent:20},{room:'MP',percent:10}]}]}));
  for(const [full,label] of [['BJ-DB','DB'],['BJ-NFX','NFX'],['SH-DC-1','DC-1'],['MP','MP']])assert.ok(html.includes('title="'+full+'">'+label+'</span>'),full);
});
