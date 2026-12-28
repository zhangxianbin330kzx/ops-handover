import {test} from 'node:test';
import assert from 'node:assert/strict';
import {batchSummary, normalizeBatchRows, parseBatchAbnormalDetail} from '../src/domain/batch.js';
import {supplementalFromRecord} from '../src/domain/sources.js';

const row = changes => ({system:'USER',region:'ROOM_A',is_abnormal:false,job_remains:398,ignore_detail:'',...changes});
const moduleFor = (data,source='upstream',mode='production') => supplementalFromRecord({snapshot:{runtime_mode:mode,supplemental:{batch:{status:'ok',source,data}}}}).batch;

test('completion, abnormality and ignored groups remain independent and do not subtract remaining jobs',()=>{
  const original = [row(),row({system:'ORDER',is_abnormal:true,job_remains:116}),row({system:'INVENTORY',job_remains:121,ignore_detail:'  保留原文\n第二行  '}),row({system:'INVENTORY',region:'ROOM_B',job_remains:0}),row({system:'INVENTORY',region:'ROOM_C',is_abnormal:true,job_remains:0})];
  const before = structuredClone(original), batch = batchSummary(moduleFor(original).data);
  assert.deepEqual([batch.systemCount,batch.groupCount,batch.abnormalCount,batch.completedCount,batch.unfinishedCount,batch.remaining,batch.ignoredCount],[3,5,2,2,3,635,1]);
  assert.equal(batch.rows[0].abnormalLabel,'无异常');
  assert.equal(batch.rows[0].completionLabel,'未完成');
  assert.equal(batch.rows[4].abnormalLabel,'有异常');
  assert.equal(batch.rows[4].completionLabel,'已完成');
  assert.equal(batch.ignoredRows[0].ignoreMark,'①');
  assert.equal(batch.ignoredRows[0].ignore_detail,'  保留原文\n第二行  ');
  assert.deepEqual(original,before);
});

test('blank ignore text is preserved but does not create an ignored group; long raw text stays complete',()=>{
  const text = ' 原文<script>literal</script>\n'.repeat(3000);
  const batch = batchSummary(moduleFor([row({ignore_detail:' \n\t '}),row({region:'ROOM_B',ignore_detail:text})]).data);
  assert.equal(batch.ignoredCount,1);
  assert.equal(batch.rows[0].ignoreIndex,0);
  assert.equal(batch.rows[1].ignoreIndex,1);
  assert.equal(batch.ignoredRows[0].ignore_detail,text);
});

test('missing, invalid or imprecise row fields become unavailable instead of normal or zero',()=>{
  const invalid = [null,42,[],row({system:''}),row({region:' '}),row({system:'a'.repeat(101)}),row({is_abnormal:'false'}),row({job_remains:'0'}),row({job_remains:true}),row({job_remains:-1}),row({job_remains:0.1}),row({job_remains:NaN}),row({job_remains:Infinity}),row({job_remains:Number.MAX_SAFE_INTEGER+1}),row({ignore_detail:null}),row({ignore_detail:[]})];
  for (const field of ['system','region','is_abnormal','job_remains','ignore_detail']) { const missing=row();delete missing[field];invalid.push(missing); }
  for (const value of invalid) {
    const result=moduleFor([value]);
    assert.equal(result.status,'error',JSON.stringify(value));
    assert.equal(result.data,null);
  }
});

test('normalizes identities, rejects duplicate pairs, excessive rows, and unsafe aggregate counts',()=>{
  assert.deepEqual(normalizeBatchRows([row({system:' USER ',region:' ROOM_A '})]),[row({abnormal_detail:''})]);
  assert.equal(moduleFor([row(),row({system:' USER '})]).status,'error');
  assert.equal(moduleFor([row({job_remains:Number.MAX_SAFE_INTEGER}),row({region:'ROOM_B',job_remains:1})]).status,'error');
  assert.equal(moduleFor([row({job_remains:Number.MAX_SAFE_INTEGER})]).status,'ok');
  assert.equal(moduleFor(Array.from({length:201},(_,index)=>row({region:String(index)}))).status,'error');
  const batch=batchSummary(moduleFor(Array.from({length:200},(_,index)=>row({region:String(index),ignore_detail:'说明'}))).data);
  assert.equal(batch.groupCount,200);
  assert.equal(batch.rows[19].ignoreMark,'⑳');
  assert.equal(batch.rows[20].ignoreMark,'[21]');
});

test('empty data, legacy dictionaries and production source identity retain their established meanings',()=>{
  for (const data of [null,[]]) {assert.equal(moduleFor(data).status,'no_data');assert.equal(moduleFor(data).data,null);}
  const legacy={summary:'历史摘要',details:['原始明细']};
  assert.deepEqual(moduleFor(legacy).data,legacy);
  assert.equal(moduleFor([row()],'sample').status,'error');
  assert.equal(moduleFor([row()],'sample','demo').status,'ok');
});

test('batch descriptions preserve source text independently of ignore text and abnormal status',()=>{
  const description = '  批次 <job> 失败\n等待重试  ';
  const data = moduleFor([row({abnormal_detail:description, ignore_detail:'忽略另一批次'}), row({region:'ROOM_B', is_abnormal:true})]).data;
  const batch = batchSummary(data);
  assert.equal(data[0].abnormal_detail,description);
  assert.equal(data[0].ignore_detail,'忽略另一批次');
  assert.equal(data[1].abnormal_detail,'');
  assert.deepEqual(batch.rows.map(item=>item.abnormalLabel),['无异常','有异常']);
  for (const invalid of [null,17,[]]) assert.equal(moduleFor([row({abnormal_detail:invalid})]).status,'error');
});

test('batch anomaly text separates failed, overdue start and overdue end names without changing source states',()=>{
  const description='失败:batch1 batch2 逾期未开始:batch3 逾期未结束:batch4';
  const parsed=parseBatchAbnormalDetail(description);
  assert.deepEqual(parsed,{groups:[
    {key:'failed',label:'失败',batches:['batch1','batch2'],count:2},
    {key:'overdue_start',label:'逾期未开始',batches:['batch3'],count:1},
    {key:'overdue_end',label:'逾期未结束',batches:['batch4'],count:1},
  ],hasUnparsed:false});
  const value=normalizeBatchRows([row({is_abnormal:false,abnormal_detail:description})]);
  parseBatchAbnormalDetail(value[0].abnormal_detail);
  assert.equal(batchSummary(value).abnormalCount,0);
  assert.equal(value[0].abnormal_detail,description);
});

test('batch anomaly headings accept both colons and whitespace, merging repeated categories and names without truncating long lists',()=>{
  const parsed=parseBatchAbnormalDetail('  逾期未结束 ： c\n失败：a\tb　失败 : a  逾期未开始: d  ');
  assert.deepEqual(parsed.groups.map(group=>[group.key,group.batches]),[
    ['failed',['a','b']],['overdue_start',['d']],['overdue_end',['c']],
  ]);
  assert.equal(parsed.hasUnparsed,false);
  const names=Array.from({length:1000},(_,index)=>'job-'+index);
  assert.deepEqual(parseBatchAbnormalDetail('失败:'+names.join(' ')).groups[0].batches,names);
});

test('unknown and partial anomaly formats remain explicitly unparsed instead of becoming normal',()=>{
  assert.deepEqual(parseBatchAbnormalDetail('任务调度异常，请核查日志'),{groups:[],hasUnparsed:true});
  assert.deepEqual(parseBatchAbnormalDetail(''),{groups:[],hasUnparsed:false});
  const partial=parseBatchAbnormalDetail('前置说明 失败:a b 未知类型:c d 逾期未开始:e');
  assert.equal(partial.hasUnparsed,true);
  assert.deepEqual(partial.groups.map(group=>group.batches),[['a','b'],['e']]);
  assert.deepEqual(parseBatchAbnormalDetail('失败： 逾期未结束：').groups.map(group=>[group.key,group.count]),[['failed',0],['overdue_end',0]]);
  assert.equal(parseBatchAbnormalDetail('失败任务:job-1').groups.length,0);
});
