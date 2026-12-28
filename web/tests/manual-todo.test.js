import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {compileScript, parse} from '@vue/compiler-sfc';
import {createRenderer, h, nextTick, shallowReactive} from 'vue';
import {renderToString} from 'vue/server-renderer';

async function load(relative, inlineTemplate=false) {
  const file=new URL(relative,import.meta.url),{descriptor}=parse(readFileSync(file,'utf8'));
  const code=compileScript(descriptor,{id:'manual-todo-test',inlineTemplate}).content
    .replace(/^import (\w+) from ['"][^'"]+\.vue['"];$/gm,'const $1 = {};')
    .replace(/from ['"]([^'"]+)['"]/g,(_,path)=>'from '+JSON.stringify(path.startsWith('.')?new URL(path,file).href:import.meta.resolve(path)));
  return (await import('data:text/javascript;base64,'+Buffer.from(code+'\n//# sourceURL='+relative+'.test.js').toString('base64'))).default;
}
const [Form,Template,App]=await Promise.all([load('../src/components/ManualTodoForm.vue'),load('../src/components/ManualTodoForm.vue',true),load('../src/App.vue')]);
function mount(t,Component,values={}) {
  const props=shallowReactive(values);let api;
  const Wrapped={...Component,setup(values,context){api=Component.setup(values,context);return ()=>null;}};
  const renderer=createRenderer({createComment:()=>({}),createText:()=>({}),createElement:()=>({}),insert(){},remove(){},
    setText(){},setElementText(){},patchProp(){},parentNode:()=>null,nextSibling:()=>null});
  const root={};renderer.render(h({setup:()=>()=>h(Wrapped,props)}),root);
  const unmount=()=>renderer.render(null,root);t.after(unmount);
  return {api,props,unmount};
}

test('manual drafts keep a stable UUID across save attempts and normalize saved fields',t=>{
  const saves=[],value=mount(t,Form,{onSave:todo=>saves.push(todo)});
  value.api.form.title='  跟进清理  ';value.api.form.owner=' 值班员 ';value.api.form.type=' 人工补充 ';
  value.api.save();value.api.save();
  assert.match(saves[0].id,/^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/);
  assert.deepEqual(saves[0],saves[1]);
  assert.equal(saves[0].title,'跟进清理');assert.equal(saves[0].sys,'未指定');assert.equal(saves[0].type,'人工补充');
  assert.notEqual(mount(t,Form).api.form.id,saves[0].id);
});

test('manual dirty status follows edits, exact restoration and unmount',t=>{
  const events=[],value=mount(t,Form,{onDirty:dirty=>events.push(dirty)});
  assert.equal(events.at(-1),false);
  value.api.form.note='尚未保存';assert.equal(events.at(-1),true);
  value.api.form.note='';assert.equal(events.at(-1),false);
  value.api.form.title='草稿';value.unmount();assert.equal(events.at(-1),false);
});

test('failed or conflicting saves retain copyable input and cannot submit stale or busy drafts',async t=>{
  const saves=[],value=mount(t,Form,{busy:false,stale:false,onSave:todo=>saves.push(todo)});
  value.api.form.title='保留内容';value.api.form.owner='值班员';
  const id=value.api.form.id;
  value.props.busy=true;await nextTick();value.api.save();assert.equal(saves.length,0);
  value.props.busy=false;value.props.stale=true;value.props.error='交接内容已更新';await nextTick();
  value.api.save();assert.equal(saves.length,0);assert.equal(value.api.form.title,'保留内容');assert.equal(value.api.form.id,id);
  assert.equal(value.api.dirty.value,true);
});

test('manual errors are visible inside the form and escaped, with a stale-data recovery instruction',async()=>{
  const html=await renderToString(h(Template,{error:'版本冲突 <script>bad</script>',stale:true}));
  assert.match(html,/<p class="error-message" role="alert">版本冲突 &lt;script&gt;bad&lt;\/script&gt;<\/p>/);
  assert.match(html,/当前输入已保留/);assert.match(html,/复制需要的内容/);
  assert.match(html,/<button[^>]*class="button primary"[^>]*disabled/);
});

async function application(t) {
  const previous=globalThis.window,events=new Map();
  globalThis.window={location:{hash:'#current'},history:{replaceState(){}},
    addEventListener:(name,fn)=>events.set(name,fn),removeEventListener:name=>events.delete(name)};
  const record={id:'manual-record',version:1,revision:1,phase:'DRAFT',handover:'evening',handover_date:'2026-11-12',runtime_mode:'demo',
    manuals:[],picks:{},snapshot:{source:'sample',runtime_mode:'demo',requests:[]},deliveries:{},brief_item_ids:[]};
  const calls=[];
  t.mock.method(globalThis,'fetch',async(url,init)=>{
    calls.push(url);
    const data=url==='api/options'?{runtime_mode:'demo',today:'2026-11-12',default_handover:'evening'}:record;
    return {ok:true,status:200,text:async()=>JSON.stringify(data)};
  });
  const result=mount(t,App);
  t.after(()=>{if(previous===undefined)delete globalThis.window;else globalThis.window=previous;});
  await nextTick();await new Promise(resolve=>setImmediate(resolve));
  return {...result,events,calls};
}

test('an edited manual form blocks modal close, route changes and browser leave until explicitly discarded',async t=>{
  const value=await application(t),app=value.api;
  app.openTodo();
  const form=mount(t,Form,{onDirty:dirty=>app.dirtyTodo.value=dirty});
  form.api.form.title='需要保留的草稿';
  app.closeDrawer();assert.equal(app.drawer.value,'todo');
  const before=value.calls.length;await app.tab('settings');assert.equal(value.calls.length,before);
  let prevented=false;const event={preventDefault(){prevented=true;}};
  value.events.get('beforeunload')(event);assert.equal(prevented,true);assert.equal(event.returnValue,'');
  await value.events.get('hashchange')();assert.equal(value.calls.length,before);assert.equal(app.drawer.value,'todo');
  form.unmount();app.closeDrawer();assert.equal(app.drawer.value,null);
});

test('a changed record version keeps the manual dialog and blocks retrying against a silently refreshed version',async t=>{
  const {api}=await application(t);api.openTodo();
  api.record.value={...api.record.value,version:2};
  assert.equal(api.todoStale.value,true);
  let saved=false;api.store.saveManualTodo=async()=>{saved=true;return true;};
  await api.saveTodo({id:'retained-id'});assert.equal(saved,false);assert.equal(api.drawer.value,'todo');
});
