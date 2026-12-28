import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {compileScript, parse} from '@vue/compiler-sfc';
import {h} from 'vue';
import {renderToString} from 'vue/server-renderer';

async function load(name) {
  const {descriptor}=parse(readFileSync(new URL('../src/components/'+name+'.vue',import.meta.url),'utf8'));
  const code=compileScript(descriptor,{id:name,inlineTemplate:true}).content
    .replace(/from ['"]vue['"]/g,'from '+JSON.stringify(import.meta.resolve('vue')))
    .replace("'../domain/handover.js'",JSON.stringify(new URL('../src/domain/handover.js',import.meta.url).href))
    .replace("'../domain/reminders.js'",JSON.stringify(new URL('../src/domain/reminders.js',import.meta.url).href));
  return (await import('data:text/javascript;base64,'+Buffer.from(code).toString('base64'))).default;
}
const [CollectionSettings,ReminderSettings]=await Promise.all([load('CollectionSettings'),load('ReminderSettings')]);
const settings={enabled:true,interval_minutes:15,version:1,last_run_at:'2026-11-12T08:00:00+08:00',last_status:'ok',next_due_at:'2026-11-12T08:15:00+08:00'};

test('collection shows a future plan only while enabled and online, preserving the last actual result',async()=>{
  for (const [status,label] of [['online','在线'],['offline','运行状态更新超时'],['unknown','未收到运行状态']]) {
    const html=await renderToString(h(CollectionSettings,{settings:{...settings,worker:{status}}}));
    assert.ok(html.includes('自动采集任务：'+label));
    assert.equal(html.includes('计划采集'),status==='online');
    assert.match(html,/最近采集.*成功/);assert.doesNotMatch(html,/服务|尚未启动|未运行|下次采集/);
    const disabled=await renderToString(h(CollectionSettings,{settings:{...settings,enabled:false,worker:{status}}}));
    assert.match(disabled,/自动采集：已关闭/);
    assert.doesNotMatch(disabled,/自动采集任务：|计划采集|class="error-message"/);
  }
});

test('reminder settings distinguish task availability from the saved switch and heartbeat from sending',async()=>{
  for (const [status,label] of [['running','在线'],['stale','运行状态更新超时'],['not_started','未收到运行状态']]) {
    const worker={status,last_seen_at:status==='not_started'?null:'2026-11-12T08:00:00+08:00'};
    const html=await renderToString(h(ReminderSettings,{settings:{...settings,worker}}));
    assert.ok(html.includes('未确认提醒任务：'+label));
    assert.equal(html.includes('最近状态更新'),!!worker.last_seen_at);
    assert.doesNotMatch(html,/提醒服务|尚未启动|最近运行/);
    const disabled=await renderToString(h(ReminderSettings,{settings:{...settings,enabled:false,worker}}));
    assert.match(disabled,/未确认提醒：已关闭/);
    assert.doesNotMatch(disabled,/未确认提醒任务：|最近状态更新/);
  }
});
