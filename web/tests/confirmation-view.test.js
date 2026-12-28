import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {compileScript, parse} from '@vue/compiler-sfc';
import {h} from 'vue';
import {renderToString} from 'vue/server-renderer';

const file=new URL('../src/components/ConfirmationView.vue',import.meta.url);
const {descriptor}=parse(readFileSync(file,'utf8'));
const code=compileScript(descriptor,{id:'confirmation-view',inlineTemplate:true}).content
  .replace(/import (\w+) from '[^']+\.vue';/g,'const $1={render:()=>null};')
  .replace(/from ['"]([^'"]+)['"]/g,(_,path)=>'from '+JSON.stringify(path.startsWith('.')?new URL(path,file).href:import.meta.resolve(path)));
const Component=(await import('data:text/javascript;base64,'+Buffer.from(code).toString('base64'))).default;

function record() {
  return {id:'handover-one',revision:1,round:1,phase:'PENDING_CONFIRM',phase_label:'待接班确认',handover:'morning',checks:{},deliveries:{},
    people:{outgoing:{kind:'ok',name:'交班调度'},incoming:{kind:'ok',name:'接班调度'}},
    snapshot:{supplemental:{}},summary:{total:3,checked:3,annotated:0,
      groups:Object.fromEntries(['inspection','alerts','todos'].map(key=>[key,{total:1,checked:1,request_status:'ok'}]))}};
}

async function render(t,value,props={}) {
  t.mock.method(globalThis,'setInterval',()=>0);
  return renderToString(h(Component,{record:value,busy:false,readOnly:false,...props}));
}

for (const role of ['outgoing','incoming']) test('completed modules still disable confirmation when '+role+' is unspecified',async t=>{
  const value=record();value.people[role]={kind:'pending',name:'待指定'};
  const html=await render(t,value);
  assert.match(html,/<button[^>]* disabled[^>]*>确认接班<\/button>/);
  assert.match(html,/请选择有效的交班人和接班人/);
  assert.match(html,/重新采集后选择人员并重新交班/);
  assert.doesNotMatch(html,/所有模块已核对，请确认接班/);
});

test('completed modules with valid dispatcher personnel allow confirmation',async t=>{
  const html=await render(t,record());
  const button=html.match(/<button[^>]*>确认接班<\/button>/)?.[0];
  assert.ok(button);assert.doesNotMatch(button,/disabled/);
  assert.match(html,/所有模块已核对，请确认接班/);
});

test('valid personnel do not bypass incomplete modules or an in-flight write',async t=>{
  const value=record();value.summary.checked=2;value.summary.groups.todos.checked=0;
  // The unfinished module is shown first; no confirmation action is exposed there.
  assert.doesNotMatch(await render(t,value),/>确认接班<\/button>/);
  assert.match(await render(t,record(),{busy:true}),/<button[^>]* disabled[^>]*>确认接班<\/button>/);
});

test('a failed source guides the operator to its explicit acknowledgement',async t=>{
  const value=record();
  value.summary.groups.inspection={total:1,checked:0,request_status:'error',
    collection_gap:{id:'collection-gap-inspection',label:'北极星巡检情况',status:'error',note:'请现场核实。'}};
  const html=await render(t,value);
  assert.match(html,/<p class="module-guide">查看采集异常说明后，点击“确认已知悉采集异常”。<\/p>/);
  assert.match(html,/>确认已知悉采集异常<\/button>/);
});

test('acknowledged gaps with manual todos still guide review of the remaining items',async t=>{
  const value=record();
  value.summary.groups.todos={total:2,checked:1,request_status:'error',
    collection_gap:{id:'collection-gap-todos',label:'当前待办',status:'error',note:'请现场核实。'}};
  value.checks['collection-gap-todos']=true;
  const html=await render(t,value);
  assert.match(html,/<p class="module-guide">已确认知悉采集异常。本模块的其他事项请单独核对。<\/p>/);
});

test('healthy record modules retain their selection instructions',async t=>{
  const value=record();
  value.summary.groups.alerts={total:2,checked:0,request_status:'ok'};
  assert.match(await render(t,value),/<p class="module-guide">勾选事项后点击“核对所选”/);
});
