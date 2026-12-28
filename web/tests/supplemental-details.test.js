import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {compileScript, parse} from '@vue/compiler-sfc';
import {createRenderer, h, nextTick, shallowReactive} from 'vue';

function componentUrl(name, dependencies = {}) {
  const file = new URL('../src/components/'+name+'.vue',import.meta.url);
  const {descriptor} = parse(readFileSync(file,'utf8'));
  const code = compileScript(descriptor,{id:'supplemental-'+name,inlineTemplate:true}).content
    .replace(/from ['"]([^'"]+)['"]/g,(_,path) => 'from '+JSON.stringify(dependencies[path] ||
      (path.startsWith('.') ? new URL(path,file).href : import.meta.resolve(path))));
  return 'data:text/javascript;base64,'+Buffer.from(code).toString('base64');
}
const reasons = componentUrl('ExceptionReasons');
const batch = componentUrl('BatchDetails',{'./ExceptionReasons.vue':reasons});
const traffic = 'data:text/javascript,export default {render(){return null}}';
const SupplementalDetails = (await import(componentUrl('SupplementalDetails',{
  './BatchDetails.vue':batch,'./TrafficSystems.vue':traffic,
}))).default;

function mounted(t) {
  const previousObserver = Object.getOwnPropertyDescriptor(globalThis,'ResizeObserver');
  Object.defineProperty(globalThis,'ResizeObserver',{configurable:true,value:class {observe(){} disconnect(){}}});
  const row = {system:'ORDER',region:'ROOM_A',is_abnormal:true,job_remains:1,
    ignore_detail:'',abnormal_detail:'失败:job-1'};
  const props = shallowReactive({kind:'batch',module:{status:'ok',source:'sample',data:[row]},
    record:{id:'record-a',revision:1,phase:'DRAFT',exception_items:[{
      id:'reason-v1',group:'batch',system:'ORDER',region:'ROOM_A',title:'ORDER · ROOM_A',reason:'',
    }]},editable:true,saveReasons:async()=>{throw new Error('A stale draft must not be saved');}});
  const events=[];
  const element = tag => ({tag,children:[],props:{},listeners:{},clientWidth:600,value:'',
    addEventListener(event,handler){this.listeners[event]=handler;},
    get options(){return this.children.filter(child=>child.tag==='option');},
    getRootNode(){return root;},focus(){},
  });
  const root=element('root');
  const renderer=createRenderer({
    createElement:element,createText:text=>({...element('#text'),text}),createComment:text=>({...element('#comment'),text}),
    setText:(node,text)=>{node.text=text;},setElementText:(node,text)=>{node.text=text;node.children=[];},
    patchProp:(node,key,old,value)=>{node.props[key]=value;},
    insert(node,parent,anchor){
      const previous=node.parent?.children.indexOf(node);
      if(previous>=0)node.parent.children.splice(previous,1);
      node.parent=parent;
      const index=anchor?parent.children.indexOf(anchor):-1;
      parent.children.splice(index<0?parent.children.length:index,0,node);
    },
    remove(node){const index=node.parent?.children.indexOf(node);if(index>=0)node.parent.children.splice(index,1);},
    parentNode:node=>node.parent,nextSibling:node=>node.parent?.children[node.parent.children.indexOf(node)+1],
  });
  renderer.render(h({setup:()=>()=>h(SupplementalDetails,{...props,onDirty:value=>events.push(value)})}),root);
  t.after(()=>{
    renderer.render(null,root);
    if(previousObserver)Object.defineProperty(globalThis,'ResizeObserver',previousObserver);
    else delete globalThis.ResizeObserver;
  });
  const nodes = (node=root) => [node,...node.children.flatMap(child=>nodes(child))];
  const text = node => (node.text || '')+node.children.map(text).join('');
  const button = label => nodes().find(node=>node.tag==='button' && text(node)===label);
  return {props,events,nodes,text,root,button};
}

for (const [name,module] of [
  ['failed',{status:'error',source:'configured',message:'批次来源采集失败',data:null}],
  ['legacy',{status:'ok',source:'sample',data:{summary:'新版本仅提供批次摘要',details:[]}}],
]) test(name+' source refresh retains the nested unsaved reason until it is discarded',async t=>{
  const view=mounted(t);
  view.nodes().find(node=>node.tag==='tr' && String(node.props.class).includes('batch-main-row')).props.onClick();await nextTick();
  const textarea=view.nodes().find(node=>node.tag==='textarea');
  const draft='已查看 job-1 的日志，正在排查连接问题';
  textarea.value=draft;textarea.listeners.input({target:textarea});await nextTick();
  assert.equal(view.events.at(-1),true);

  view.props.record={...view.props.record,revision:2,exception_items:[]};
  view.props.module=module;await nextTick();
  assert.equal(view.nodes().find(node=>node.tag==='textarea'),textarea,'The original editor must remain mounted');
  assert.equal(textarea.value,draft);
  assert.equal(view.events.at(-1),true,'The parent dirty guard must remain active');
  assert.equal(textarea.props.readonly,true);
  assert.match(view.text(view.root),/批次来源已更新，暂保留原明细和未保存原因/);
  assert.match(view.text(view.root),/记录已更新，当前草稿不能覆盖新版本/);
  assert.equal(view.button('保存原因').props.disabled,true);

  view.button('放弃修改').props.onClick();await nextTick();
  assert.equal(view.events.at(-1),false);
  assert.equal(view.nodes().some(node=>node.tag==='textarea'),false);
  assert.match(view.text(view.root),name==='failed'?/批次来源采集失败/:/新版本仅提供批次摘要/);
});
