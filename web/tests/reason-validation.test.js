import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {reasonError, reasonTemplates} from '../src/domain/reason-validation.js';

const cases = JSON.parse(readFileSync(new URL('../../backend/tests/fixtures/reason_validation.json',import.meta.url),'utf8'));
for (const item of cases) test('reason rule: '+JSON.stringify(item.text),()=>{
  assert.equal(!reasonError(item.text),item.valid);
});

test('each module template has explicit empty slots and no prefilled outcome',()=>{
  assert.deepEqual(Object.keys(reasonTemplates),['inspection','alerts','batch']);
  for (const template of Object.values(reasonTemplates)) {
    assert.match(reasonError(template),/占位符/);
    assert.match(template,/原因或排查进展/);
    assert.doesNotMatch(template,/已恢复|无影响|无异常/);
    const completed = template.replace(/【请填写：[^】]+】/gu,'待查，已导出日志交应用组核对');
    assert.equal(reasonError(completed),'');
  }
});
