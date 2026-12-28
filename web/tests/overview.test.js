import {test} from 'node:test';
import assert from 'node:assert/strict';
import {summaryTone, changeGroupTone} from '../src/domain/overview.js';

test('overview status colors distinguish pending, recovered and unknown source values', () => {
  assert.equal(summaryTone('异常'),'danger');
  assert.equal(summaryTone('警告'),'warning');
  assert.equal(summaryTone('已关闭'),'success');
  assert.equal(summaryTone('事件恢复'),'success');
  assert.equal(summaryTone('处理中'),'info');
  assert.equal(summaryTone('未完成'),'warning');
  assert.equal(summaryTone('未关闭'),'warning');
  assert.equal(summaryTone('无数据待核实'),'warning');
  assert.equal(summaryTone('严重'),'danger');
  assert.equal(summaryTone('模拟推送成功'),'info');
  for (const label of ['0','1','异常已恢复','未确认关闭','自定义状态',0,null,undefined])
    assert.equal(summaryTone(label),'neutral');
});

test('change colors reflect the group rather than imply a successful execution', () => {
  assert.equal(changeGroupTone('preAuditList'),'warning');
  assert.equal(changeGroupTone('todoCountList'),'scheduled');
  assert.equal(changeGroupTone('doingList'),'info');
  assert.equal(changeGroupTone('finishedList'),'success');
  assert.equal(changeGroupTone('elseList'),'neutral');
});

test('change status colors keep pending approval, scheduled, running and finished distinct', () => {
  for (const [label,tone] of [['待审批','warning'],['审批中','warning'],['预审','warning'],
    ['待实施','scheduled'],['实施中','info'],['已完成','success'],['失败','danger'],
    ['取消','neutral'],['未提供','neutral'],['','neutral']]) {
    assert.equal(summaryTone(label),tone);
  }
});
