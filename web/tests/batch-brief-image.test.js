import {test} from 'node:test';
import assert from 'node:assert/strict';
import BriefImage from '../src/domain/brief-image.js';

const changes={count:1,kind:'ok',message:'',groups:[{label:'执行中',count:1}]};
function brief(data,day=false,status='ok') {
  return {title:'值班交接简报',scopeLine:'2026-11-02',shiftLine:day?'白班':'晚班',metaLine:'V1',sourceLabel:'接口数据',
    roles:[{name:'交班人',source:'排班接口'},{name:'接班人',source:'排班接口'}],
    inspection:{count:1,kind:'bad',message:''},alerts:{count:0,kind:'ok',message:'无告警',statuses:[]},
    online:{status:'unconfigured',source:'unconfigured',message:'联机来源未接入',data:null},
    batch:{status,source:'upstream',message:'批次来源获取失败',data},
    changes:day?changes:null,
    todos:{count:1,source:'接口 1 条',selectionLabel:'已选重点 1 条',displayNote:'展示 1 / 共 1',items:[{title:'保留待办内容',label:'TODO-1',owner:'值班人'}]},
    footer:'完整明细见工作台'};
}

function render(value) {
  const previous=Object.getOwnPropertyDescriptor(globalThis,'document'), texts=[], boxes=[];
  const context={
    measureText(value) {
      const size=Number(this.font.match(/ ([\d.]+)px /)?.[1] || 16);
      return {width:[...String(value)].reduce((sum,char)=>sum+(char.codePointAt(0)>255?size:size*0.6),0)};
    },
    fillRect(){},beginPath(){},roundRect(x,y,w,h){boxes.push({x,y,w,h});},fill(){},
    fillText(value,x,y){texts.push({text:value,x,y,width:this.measureText(value).width,color:this.fillStyle});},
  };
  const canvas={getContext:()=>context,toDataURL:()=>'data:image/png;test'};
  Object.defineProperty(globalThis,'document',{configurable:true,value:{createElement:()=>canvas}});
  try {
    const result=BriefImage.render(value);
    assert.equal(result,'data:image/png;test');
    return {texts,boxes,canvas,allText:texts.map(item=>item.text).join('\n')};
  } finally {
    if(previous)Object.defineProperty(globalThis,'document',previous);else delete globalThis.document;
  }
}

test('change PNG prints one automation ratio per nonempty group and keeps empty groups compact',()=>{
  const value=brief([],true);
  value.changes={count:3,kind:'ok',groups:[
    {label:'待实施',count:2,stats:{totalCount:2,autoCount:1,manualCount:1,unknownModeCount:0,autoPercent:50}},
    {label:'其他',count:1,stats:{totalCount:1,autoCount:0,manualCount:0,unknownModeCount:1,autoPercent:0}},
    {label:'实施中',count:0,stats:{totalCount:0,autoPercent:null}},
  ]};
  const output=render(value);
  assert.match(output.allText,/待实施 2 条｜自动化占比：50%/);
  assert.match(output.allText,/其他 1 条｜自动化占比：待核实/);
  assert.match(output.allText,/实施中 0 条/);
  assert.doesNotMatch(output.allText,/实施中 0 条｜自动化/);
});

test('brief PNG uses OPS branding and business date without revision, round or collection metadata',()=>{
  const value=brief([{system:'USER',region:'DB',is_abnormal:false,job_remains:0,ignore_detail:''}]);
  value.metaLine='V99 · 第 7 轮 · 采集 2026-11-02T10:10:54';
  value.collectionGaps=[{label:'告警大屏监控',status:'error',note:'数据获取失败'}];
  value.alerts={count:null,kind:'error'};
  const output=render(value);
  assert.match(output.allText,/OPS运维团队 \/ 交接摘要/);
  assert.match(output.allText,/2026-11-02 · 晚班/);
  assert.match(output.allText,/交班人/);
  assert.match(output.allText,/接班人/);
  assert.doesNotMatch(output.allText,/V99|第 7 轮|采集|10:10:54|应用 SRE|带缺项交接|数据获取失败|完整缺项说明/);
  assert.match(output.allText,/告警大屏监控\n数据待核实/);
  const header=output.boxes.find(box=>box.y===0);
  const firstMetric=output.texts.find(item=>item.text==='北极星巡检情况');
  assert.ok(header.h<180 && firstMetric.y-header.h<=45);
  assert.ok(output.texts.filter(item=>item.text==='排班接口').every(item=>item.y<header.h));
  assert.ok(output.texts.filter(item=>item.y<header.h).every(item=>item.y+24<header.h));
});

for(const day of [false,true])test((day?'day':'night')+' batch PNG separates all three issue counts, remaining jobs and per-room ignores',()=>{
  const rows=[
    {system:'DONE',region:'DB',is_abnormal:false,job_remains:0,ignore_detail:''},
    {system:'PENDING',region:'NFX',is_abnormal:false,job_remains:12,ignore_detail:'忽略原文 <b>literal</b>\n第二行'},
    {system:'ALERT',region:'HF',is_abnormal:true,job_remains:0,ignore_detail:'',abnormal_detail:'失败: F1 逾期未开始: S1 S2 逾期未结束: E1'},
  ];
  const before=structuredClone(rows), output=render(brief(rows,day));
  const batchHeader=output.texts.find(item=>item.text==='批次监控');
  assert.equal(batchHeader.x,66);
  const headerBox=output.boxes.find(box=>box.h===38);
  assert.equal(headerBox.w,868);
  assert.deepEqual(output.texts.filter(item=>['DONE','PENDING','ALERT'].includes(item.text)).map(item=>item.text),['ALERT','PENDING','DONE']);
  const alertY=output.texts.find(item=>item.text==='ALERT').y;
  const pendingY=output.texts.find(item=>item.text==='PENDING').y;
  assert.deepEqual(output.texts.filter(item=>item.y===alertY).map(item=>item.text),['ALERT','HF','失败 1 · 逾期未开始 2 · 逾期未结束 1','0','无']);
  assert.deepEqual(output.texts.filter(item=>item.y===pendingY).map(item=>item.text),['PENDING','NFX','无异常','12','有']);
  assert.deepEqual(output.texts.filter(item=>item.y===headerBox.y+9).map(item=>item.text),['系统','机房','异常情况','未完成','忽略批次']);
  assert.match(output.allText,/异常 1 组 · 未完成 1 组 · 剩余 12 批/);
  assert.match(output.allText,/已完成 2 \/ 3 组/);
  assert.match(output.allText,/含忽略明细 1 组/);
  assert.doesNotMatch(output.allText,/· F1/);
  assert.doesNotMatch(output.allText,/忽略原文|第二行|忽略批次明细摘要|①|· S1|· S2|· E1/);
  assert.match(output.allText,/完整名单见平台/);
  assert.match(output.allText,/保留待办内容/);
  assert.match(output.allText,/请在工作台核对异常/);
  assert.doesNotMatch(output.allText,/逐项核对/);
  assert.equal(output.texts.some(item=>item.text==='变更交接'),day);
  if(day)assert.equal(output.texts.find(item=>item.text==='变更交接').x,66);
  assert.deepEqual(rows,before);
});

test('200 batch rows keep 12 table rows without exposing ignored lists or growing the image',()=>{
  const rows=Array.from({length:200},(_,index)=>({
    system:'SYS-'+String(index).padStart(3,'0'),region:'机房名称'.repeat(25),
    is_abnormal:index===199,job_remains:index===199?0:1,
    ignore_detail:'原始忽略说明\n'.repeat(3000),
  }));
  rows[0].system='长系统名称'.repeat(20);
  const before=structuredClone(rows), output=render(brief(rows,true)), header=output.boxes.find(box=>box.h===38);
  const firstRowY=header.y+48, lastRowY=firstRowY+42*11;
  const cells=output.texts.filter(item=>item.y>=firstRowY && item.y<=lastRowY);
  const systemCells=cells.filter(item=>item.x===76);
  assert.equal(systemCells.length,12);
  assert.equal(systemCells[0].text,'SYS-199');
  assert.equal(cells.length,60);
  const maxWidths=new Map([[76,130],[226,80],[326,360],[706,90],[816,108]]);
  for(const cell of cells)assert.ok(cell.width<=maxWidths.get(cell.x),cell.text+' exceeds its cell width');
  assert.match(output.allText,/展示 12 \/ 共 200 组/);
  assert.match(output.allText,/其余 188 组见平台/);
  assert.match(output.allText,/未完成 199 组 · 剩余 199 批/);
  assert.match(output.allText,/含忽略明细 200 组/);
  assert.doesNotMatch(output.allText,/原始忽略说明|\[200\]|忽略批次明细摘要/);
  assert.ok(!systemCells.some(item=>item.text==='SYS-150'));
  assert.ok(output.canvas.height<3000,'bounded batch image height: '+output.canvas.height);
  assert.ok(output.texts.every(item=>item.text.length<180));
  const shortOutput=render(brief(rows.slice(0,12),true));
  assert.ok(output.canvas.height<=shortOutput.canvas.height+80,'extra rows add a notice, not extra table or note rows');
  assert.deepEqual(rows,before);
});

for(const day of [false,true])test((day?'day':'night')+' legacy batch dictionary keeps its summary and three detail lines',()=>{
  const output=render(brief({summary:'旧格式批次摘要',details:['旧明细一','旧明细二','旧明细三','旧明细四']},day));
  assert.match(output.allText,/旧格式批次摘要/);
  assert.match(output.allText,/旧明细一/);
  assert.match(output.allText,/旧明细三/);
  assert.doesNotMatch(output.allText,/旧明细四/);
  assert.match(output.allText,/其余 1 条详情见完整报表/);
  assert.ok(!output.boxes.some(box=>box.h===38));
  if(day)assert.equal(output.texts.find(item=>item.text==='变更交接').x,536);
});

test('ignored groups beyond the twelve visible rows stay in totals without a detached ignore summary',()=>{
  const rows=Array.from({length:14},(_,index)=>({
    system:'SYS-'+String(index).padStart(3,'0'),region:'DB',is_abnormal:false,job_remains:1,
    ignore_detail:index>=12?'仅在未展示行的忽略原文':'',
  }));
  const output=render(brief(rows));
  assert.match(output.allText,/含忽略明细 2 组/);
  assert.match(output.allText,/其余 2 组见平台/);
  assert.doesNotMatch(output.allText,/SYS-012|SYS-013|忽略批次明细摘要|仅在未展示行的忽略原文/);
  rows[0].ignore_detail='当前展示行的忽略原文';
  const partlyVisible=render(brief(rows));
  assert.match(partlyVisible.allText,/含忽略明细 3 组/);
  assert.match(partlyVisible.allText,/其余 2 组见平台/);
  assert.doesNotMatch(partlyVisible.allText,/当前展示行的忽略原文|忽略批次明细摘要/);
  const firstRowY=partlyVisible.texts.find(item=>item.text==='SYS-000').y;
  assert.equal(partlyVisible.texts.find(item=>item.y===firstRowY && item.x===816).text,'有');
});

test('batch PNG never presents missing or unrecognized abnormal details as no issue',()=>{
  const rows=[
    {system:'MISSING',region:'DB',is_abnormal:true,job_remains:0,ignore_detail:''},
    {system:'UNKNOWN',region:'DB',is_abnormal:true,job_remains:1,ignore_detail:'',abnormal_detail:'未知状态: UNKNOWN-JOB'},
    {system:'PARTIAL',region:'DB',is_abnormal:true,job_remains:1,ignore_detail:'',abnormal_detail:'失败: F1 未知状态: UNKNOWN-JOB'},
    {system:'EMPTY',region:'DB',is_abnormal:true,job_remains:1,ignore_detail:'',abnormal_detail:'失败:'},
    {system:'CONFLICT',region:'DB',is_abnormal:false,job_remains:0,ignore_detail:'',abnormal_detail:'失败: F2 F3'},
  ];
  const output=render(brief(rows));
  const issues=system=>{
    const y=output.texts.find(item=>item.text===system).y;
    return output.texts.filter(item=>item.y===y).map(item=>item.text).slice(2,3);
  };
  assert.deepEqual(issues('MISSING'),['明细待核实']);
  assert.deepEqual(issues('UNKNOWN'),['明细待核实']);
  assert.deepEqual(issues('PARTIAL'),['失败 1 · 明细待核实']);
  assert.deepEqual(issues('EMPTY'),['失败 待核实']);
  assert.deepEqual(issues('CONFLICT'),['失败 2 · 状态与描述不一致']);
  assert.match(output.allText,/已识别：失败 3 个/);
  assert.doesNotMatch(output.allText,/逾期未开始|逾期未结束|无异常/);
  assert.match(output.allText,/还有 5 组明细待核实，已识别数量可能不完整/);
  assert.doesNotMatch(output.allText,/UNKNOWN-JOB/);
  const unidentified=render(brief(rows.slice(0,2)));
  assert.doesNotMatch(unidentified.allText,/已识别：|失败|逾期未开始|逾期未结束|无异常/);
  assert.match(unidentified.allText,/还有 2 组明细待核实，已识别数量可能不完整/);
});

test('120 failures per group show only category counts with a bounded image height',()=>{
  const rows=Array.from({length:200},(_,index)=>({
    system:'FAIL-'+String(index).padStart(3,'0'),region:'DB',is_abnormal:true,job_remains:120,ignore_detail:'忽略批次原文'.repeat(3000),
    abnormal_detail:'失败: '+Array.from({length:120},(_,job)=>'F'+index+'-'+job+'-'+('单号'.repeat(100))).join(' ')+' 逾期未开始: START-1 START-2 逾期未结束: END-1',
  }));
  rows[199].abnormal_detail+=' 未知状态: HIDDEN-JOB';
  const before=structuredClone(rows), output=render(brief(rows)), header=output.boxes.find(box=>box.h===38);
  const firstRowY=header.y+48, lastRowY=firstRowY+42*11;
  const cells=output.texts.filter(item=>item.y>=firstRowY && item.y<=lastRowY);
  assert.equal(cells.length,60);
  assert.equal(cells.filter(item=>item.text==='失败 120 · 逾期未开始 2 · 逾期未结束 1').length,12);
  assert.match(output.allText,/异常 200 组 · 未完成 200 组 · 剩余 24000 批/);
  assert.match(output.allText,/已完成 0 \/ 200 组/);
  assert.match(output.allText,/含忽略明细 200 组/);
  assert.match(output.allText,/已识别：失败 24000 个 · 逾期未开始 400 个 · 逾期未结束 200 个/);
  assert.match(output.allText,/还有 1 组明细待核实，已识别数量可能不完整/);
  assert.doesNotMatch(output.allText,/失败批次预览|· F|START-1|END-1|忽略批次原文|HIDDEN-JOB/);
  assert.ok(output.canvas.height<2400,'bounded batch image height: '+output.canvas.height);
  const shortOutput=render(brief(rows.slice(0,12)));
  assert.ok(output.canvas.height<=shortOutput.canvas.height+80);
  assert.deepEqual(rows,before);
});

test('an unavailable batch source does not render a successful table even if stale rows are present',()=>{
  const output=render(brief([{system:'STALE',region:'DB',is_abnormal:false,job_remains:0,ignore_detail:''}],true,'error'));
  assert.match(output.allText,/批次监控\n数据待核实/);
  assert.doesNotMatch(output.allText,/正式接口|来源获取失败|来源未接入|接口 1 条/);
  assert.doesNotMatch(output.allText,/STALE|剩余 0 批|已完成/);
  assert.ok(!output.boxes.some(box=>box.h===38));
});


test('traffic PNG keeps actual room names, reported values and the switch of a system without flows',()=>{
  const value=brief([]);
  value.online={status:'ok',source:'upstream',data:[
    {code:'APP1',name:'账户处理',autoSwitch:true,flows:[{room:'ROOM-A',percent:64.5},{room:'ROOM-C',percent:35.5}]},
    {code:'CUSTOM',name:'多机房系统',autoSwitch:false,flows:[{room:'新机房',percent:0},{room:'其他机房',percent:null}]},
    {code:'APP2',name:'支付平台',autoSwitch:true,flows:[]},
  ]};
  const {texts}=render(value);
  const at=label=>texts.find(entry=>entry.text===label).y;
  assert.ok(texts.some(entry=>entry.text==='ROOM-A 64.5%'));
  assert.ok(texts.some(entry=>entry.text==='ROOM-C 35.5%'));
  assert.ok(texts.some(entry=>entry.text==='新机房 0%'));
  assert.ok(texts.some(entry=>entry.text==='其他机房 未提供'));
  const pay=texts.filter(entry=>entry.y>=at('APP2') && entry.y<at('批次监控'));
  assert.ok(pay.some(entry=>entry.text==='未返回机房流量'));
  assert.ok(pay.some(entry=>entry.text==='开启'));
  assert.ok(!pay.some(entry=>entry.text.includes('%')));
});

test('a lone secondary room keeps its right-hand label and bar in the brief',()=>{
  const value=brief([]);
  value.online={status:'ok',source:'upstream',data:[
    {code:'PAIR',flows:[{room:'DB',percent:25},{room:'MP',percent:75}]},
    {code:'SINGLE',flows:[{room:'BJ-NFX',percent:60}]},
  ]};
  const {texts,boxes}=render(value);
  const label=text=>texts.find(entry=>entry.text===text);
  assert.ok(label('DB 25%').x<label('MP 75%').x);
  assert.equal(label('NFX 60%').x,label('MP 75%').x);
  const bars=boxes.filter(box=>box.h===7 && box.y>label('SINGLE').y);
  assert.equal(bars.length,2);
  assert.ok(bars[1].x>bars[0].x);
  assert.ok(Math.abs(bars[0].x+bars[0].w-bars[1].x-bars[1].w)<1e-9);
});

test('traffic PNG shows all nine systems as compact rows before the next section',()=>{
  const value=brief([]);
  value.online={status:'ok',source:'upstream',data:Array.from({length:9},(_,index)=>({
    code:'SYS'+(index+1),name:'系统 '+(index+1),autoSwitch:index%3===0?null:index%3===1,
    flows:Array.from({length:index%3+1},(_,room)=>({room:'机房'+(room+1),percent:room===0?0:null})),
  }))};
  const output=render(value), codes=output.texts.filter(item=>/^SYS\d+$/.test(item.text));
  assert.deepEqual(codes.map(item=>item.text),value.online.data.map(row=>row.code));
  assert.equal(new Set(codes.map(item=>item.x)).size,1);
  assert.equal(new Set(codes.map(item=>item.y)).size,9);
  for(let index=0;index<8;index++)assert.ok(codes[index+1].y>codes[index].y);
  assert.ok(codes[8].y-codes[0].y<650,'all nine systems use compact rows');
  assert.ok(output.texts.find(item=>item.text==='批次监控').y>codes[8].y);
  assert.match(output.allText,/9 个系统/);
  assert.match(output.allText,/机房1 0%/);
  assert.match(output.allText,/机房2 未提供/);
  assert.match(output.allText,/机房流量分配/);
});

test('traffic PNG retains reported ratios and draws partial or excessive totals with verification labels',()=>{
  const value=brief([]);
  value.online={status:'ok',source:'upstream',data:[
    {code:'VALID',name:'完整占比',autoSwitch:true,flows:[{room:'BJ-DB',percent:0},{room:'BJ-NFX',percent:65},{room:'BJ-MP',percent:35}]},
    {code:'PARTIAL',name:'合计不完整',autoSwitch:false,flows:[{room:'机房一',percent:60},{room:'机房二',percent:20}]},
    {code:'OVER',name:'合计超出',autoSwitch:true,flows:[{room:'机房一',percent:80},{room:'机房二',percent:40}]},
    {code:'LOW_ROUND',name:'舍入偏低',autoSwitch:true,flows:[{room:'机房一',percent:50},{room:'机房二',percent:49.99}]},
    {code:'HIGH_ROUND',name:'舍入偏高',autoSwitch:true,flows:[{room:'机房一',percent:50},{room:'机房二',percent:50.01}]},
    {code:'LONG',name:'多机房',autoSwitch:null,flows:Array.from({length:5},(_,i)=>({room:'较长的机房标识'+i,percent:null}))},
  ]};
  const output=render(value);
  assert.match(output.allText,/DB 0%/);assert.match(output.allText,/NFX 65%/);assert.match(output.allText,/MP 35%/);
  assert.match(output.allText,/机房一 60%/);assert.match(output.allText,/机房二 20%/);
  const rowTop=code=>output.texts.find(item=>item.text===code).y-11;
  const bars=code=>{
    const index=value.online.data.findIndex(row=>row.code===code);
    const bottom=index+1<value.online.data.length?rowTop(value.online.data[index+1].code):output.texts.find(item=>item.text==='批次监控').y;
    return output.boxes.filter(box=>box.h===7 && box.y>=rowTop(code) && box.y<bottom);
  };
  const [track,...partial]=bars('PARTIAL');
  assert.equal(partial.length,2);
  assert.ok(Math.abs(partial[0].w/track.w-.6)<1e-9);
  assert.ok(Math.abs(partial[1].w/track.w-.2)<1e-9);
  const [overTrack,...over]=bars('OVER');
  assert.equal(over.length,2);
  assert.ok(Math.abs(over[0].w/over[1].w-2)<1e-9,'preserve reported relative sizes');
  assert.ok(Math.abs(over.reduce((sum,box)=>sum+box.w,0)-overTrack.w)<1e-9,'bar stays within its column');
  assert.match(output.allText,/机房一 80%/);assert.match(output.allText,/机房二 40%/);
  assert.equal(bars('LONG').length,1,'unknown percentages retain only the empty track');
  assert.equal(output.texts.filter(item=>item.text==='占比待核实').length,3);
  for(const code of ['LOW_ROUND','HIGH_ROUND']) {
    assert.equal(bars(code).length,3);
    assert.ok(!output.texts.some(item=>item.text==='占比待核实' && item.y>=rowTop(code) && item.y<rowTop(code)+60));
  }
  assert.equal(output.texts.filter(item=>item.text.includes('较长的机房标识')).length,5);
  const trafficStart=output.texts.find(item=>item.text==='交易流量监控').y,trafficEnd=output.texts.find(item=>item.text==='批次监控').y;
  assert.ok(output.texts.filter(item=>item.y>trafficStart && item.y<trafficEnd).every(item=>item.x+item.width<=934));
});


test('brief header expands to keep long staffing information clear of the first metric',()=>{
  const value=brief([]);
  value.roles=[{name:'交班人员'.repeat(14),source:'前一日晚班 调度'}, {name:'接班人员',source:'当日白班 调度'}];
  const output=render(value),header=output.boxes.find(box=>box.y===0);
  const source=output.texts.find(item=>item.text==='前一日晚班 调度');
  const first=output.texts.find(item=>item.text==='北极星巡检情况');
  assert.ok(header.h>180 && source.y+18<header.h && header.h<first.y);
});

test('exception notes do not change the summary image',()=>{
  const value=brief([]), original=render(value);
  value.exceptionItems=[{group:'inspection',title:'接口耗时',reason:'上游响应延迟'}];
  const preview=render(value);
  assert.equal(preview.allText,original.allText);
  assert.equal(preview.canvas.height,original.canvas.height);
  assert.match(preview.allText,/1 项异常/);
});
