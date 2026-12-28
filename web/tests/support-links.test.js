import {test} from 'node:test';
import assert from 'node:assert/strict';
import {normalizeSupportUrl} from '../src/domain/support-links.js';
import {readFileSync} from 'node:fs';
import {compileScript, parse} from '@vue/compiler-sfc';
import {h} from 'vue';
import {renderToString} from 'vue/server-renderer';

const file = new URL('../src/components/HeaderSupport.vue',import.meta.url);
const {descriptor} = parse(readFileSync(file,'utf8'));
const code = compileScript(descriptor,{id:'header-support',inlineTemplate:true}).content
  .replace(/from ['"]([^'"]+)['"]/g,(_,path)=>'from '+JSON.stringify(path.startsWith('.')?new URL(path,file).href:import.meta.resolve(path)));
const HeaderSupport = (await import('data:text/javascript;base64,'+Buffer.from(code).toString('base64'))).default;

test('support links accept absolute HTTP and HTTPS destinations',()=>{
  assert.equal(normalizeSupportUrl('https://help.example.test/guide?q=handover#start'),'https://help.example.test/guide?q=handover#start');
  assert.equal(normalizeSupportUrl('http://feedback.example.test:8080/form'),'http://feedback.example.test:8080/form');
  assert.equal(normalizeSupportUrl('  HTTPS://HELP.EXAMPLE.TEST/guide  '),'https://help.example.test/guide');
});

test('unconfigured or malformed support links stay unavailable',()=>{
  for(const value of [undefined,null,'','   ',42,{},[],'https://','http://[invalid]','not a URL'])
    assert.equal(normalizeSupportUrl(value),'',String(value));
});

test('support links reject script, local, relative and non-HTTP destinations',()=>{
  for(const value of ['javascript:alert(1)','data:text/html,test','file:///tmp/help.html','ftp://help.example.test','mailto:help@example.test','//help.example.test/guide','/help','#help','https:help.example.test'])
    assert.equal(normalizeSupportUrl(value),'',value);
});

for (const [prop, label, path] of [['dutyCalendarUrl','值班日历','calendar'],['dutySigninUrl','值班签到','signin']]) {
test(label+' opens its configured page in a separate tab without granting opener access',async()=>{
  const html = await renderToString(h(HeaderSupport,{[prop]:'https://schedule.example.test/'+path}));
  const link = html.match(/<a\b[^>]*>/)?.[0];
  assert.ok(link);
  assert.ok(link.includes('href="https://schedule.example.test/'+path+'"'));
  assert.match(link,/target="_blank"/);
  assert.match(link,/rel="noopener noreferrer"/);
  assert.ok(link.includes('aria-label="'+label+'（在新标签页打开）"'));
});

for (const value of ['', 'javascript:alert(1)']) test('unavailable '+label+' remains visible without a destination: '+value,async()=>{
  const html = await renderToString(h(HeaderSupport,{[prop]:value}));
  const button = html.match(new RegExp('<button\\b[^>]*aria-label="'+label+'（暂未开放）"[^>]*>'))?.[0];
  assert.ok(button);
  assert.match(button,/aria-disabled="true"/);
  assert.doesNotMatch(button,/href=/);
});
}
