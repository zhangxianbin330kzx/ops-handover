import OpsData from './ops-data.js';
import {infoTitles, rightsSummary, systemCounts} from './handover-info.js';
import {batchIssueTypes, batchSummary, parseBatchAbnormalDetail} from './batch.js';
import {automationLabel} from './changes.js';
import {isLoneSecondaryRoom, isThreeRoomActive, trafficRoomColor, trafficRoomLabels} from './traffic-layout.js';

/* 将共用摘要模型排成单张 PNG；告警和巡检不绘制原始明细。 */
const OpsBriefImage = (() => {
  function render(brief) {
    const width=1000, margin=40, gap=20, contentWidth=width-margin*2, half=(contentWidth-gap)/2;
    const canvas=document.createElement('canvas'), ctx=canvas.getContext('2d'), commands=[];
    const colors={ink:'#172b4d',muted:'#61738a',blue:'#3265d7',green:'#16745c',red:'#b7354b',amber:'#a46b16'};
    function box(x,y,w,h,fill,radius=16){const cmd={type:'box',x,y,w,h,fill,radius};commands.push(cmd);return cmd;}
    function text(value,x,y,w,size=20,color=colors.ink,weight='400') {
      const font=weight+' '+size+'px "PingFang SC","Microsoft YaHei",sans-serif';
      ctx.font=font;
      for(const paragraph of String(value).split('\n')){
        let line='';
        const emit=()=>{commands.push({type:'text',text:line,x,y,font,color});y+=size*1.45;};
        for(const char of paragraph){
          if(line&&ctx.measureText(line+char).width>w){emit();line='';}
          line+=char;
        }
        emit();
      }
      return y;
    }
    function singleLine(value,x,y,w,size=16,color=colors.ink,weight='400') {
      const font=weight+' '+size+'px "PingFang SC","Microsoft YaHei",sans-serif';
      ctx.font=font;
      const chars=[...OpsData.shortText(value,160)];
      if(ctx.measureText(chars.join('')).width>w){
        while(chars.length && ctx.measureText(chars.join('')+'…').width>w)chars.pop();
        chars.push('…');
      }
      commands.push({type:'text',text:chars.join(''),x,y,font,color});
      return y+size*1.45;
    }
    function panel(x,y,w,draw,fill='#ffffff') {
      const background=box(x,y,w,0,fill);
      const bottom=draw(x+26,y+24,w-52)+24;
      background.h=bottom-y;
      return {bottom,background};
    }
    function pair(y,left,right){
      const a=left(margin,y,half),b=right(margin+half+gap,y,half),bottom=Math.max(a.bottom,b.bottom);
      a.background.h=b.background.h=bottom-y;
      return bottom+gap;
    }
    const stateColor=kind=>kind==='bad'?colors.red:['error','loading','unknown'].includes(kind)?colors.amber:kind==='ok'?colors.green:colors.blue;

    const header=box(0,0,width,0,'#172b4d',0);
    text('OPS运维团队 / 交接摘要',margin,16,contentWidth,15,'#b6c8e5','500');
    const titleBottom=text(brief.title,margin,41,300,30,'#ffffff','700');
    const periodBottom=text(brief.scopeLine+' · '+brief.shiftLine,margin+325,48,contentWidth-325,18,'#e5edf9');
    const divider=Math.max(titleBottom,periodBottom)+9;
    box(margin,divider,contentWidth,1,'#3e506d',0);
    const roleTop=divider+12;
    const roleBottoms=brief.roles.map((person,index)=>{
      const x=margin+index*(half+gap);
      text(index?'接班人':'交班人',x,roleTop+3,64,15,'#b6c8e5','500');
      const nameBottom=text(person.name,x+66,roleTop,half-66,21,'#ffffff','600');
      return text(person.source,x+66,nameBottom+1,half-66,15,'#d3deef');
    });
    header.h=Math.max(...roleBottoms)+14;
    let y=header.h+gap;
    y=pair(y,
      (x,top,w)=>panel(x,top,w,(px,py,pw)=>{
        const item=brief.inspection;
        py=text('北极星巡检情况',px,py,pw,19,colors.ink,'600');
        if(item.count===null)return text('数据待核实',px,py+14,pw,24,colors.amber);
        py=text(item.count===0?'正常':item.count+' 项异常',px,py+14,pw,34,stateColor(item.kind),'700');
        return text(item.count===0?'北极星巡检正常':'请在工作台核对异常',px,py+12,pw,17,colors.muted);
      }),
      (x,top,w)=>panel(x,top,w,(px,py,pw)=>{
        const item=brief.alerts;
        py=text('告警大屏监控',px,py,pw,19,colors.ink,'600');
        if(item.count===null)return text('数据待核实',px,py+14,pw,24,colors.amber);
        py=text(item.count+' 条',px,py+14,pw,34,stateColor(item.kind),'700');
        const statuses=item.statuses.slice(0,4).map(s=>OpsData.shortText(s.label,20)+' '+s.count+' 条');
        if(item.statuses.length>4)statuses.push('其他状态 '+item.statuses.slice(4).reduce((total,s)=>total+s.count,0)+' 条');
        return text(statuses.length?statuses.join(' · '):item.message,px,py+12,pw,17,colors.muted);
      }));
    y=panel(margin,y,contentWidth,(x,top,w)=>{
      const item=brief.online;
      top=text('交易流量监控',x,top,w,23,colors.ink,'600');
      if(item.status!=='ok')return text('数据待核实',x,top+10,w,18,colors.amber);
      top=text(item.data.length+' 个系统 · '+OpsData.switchSummary(item.data),x,top+8,w,15,colors.muted)+16;
      if(!item.data.length)return text('未返回系统流量数据',x,top,w,17,colors.muted);
      const systemWidth=210, stateWidth=116, flowX=x+systemWidth, flowWidth=w-systemWidth-stateWidth-20;
      box(x,top,w,34,'#f1f5fa',4);
      singleLine('系统',x+10,top+7,systemWidth-20,15,colors.muted,'500');
      singleLine('机房流量分配',flowX,top+7,flowWidth,15,colors.muted,'500');
      singleLine('自动切换',x+w-stateWidth+8,top+7,stateWidth-16,15,colors.muted,'500');
      top+=34;
      for(const [index,row] of item.data.entries()) {
        const rowTop=top, background=box(x,rowTop,w,0,row.autoSwitch===false?'#fffbef':row.autoSwitch===null?'#f7f8fa':index%2?'#fafbfd':'#ffffff',0);
        const code=OpsData.shortText(row.code,160);
        ctx.font='600 17px "PingFang SC","Microsoft YaHei",sans-serif';
        box(x+8,rowTop+9,Math.min(systemWidth-24,ctx.measureText(code).width+12),26,'#eaf1fb',4);
        const codeBottom=singleLine(code,x+14,rowTop+11,systemWidth-36,17,'#2b5797','600');
        const nameBottom=singleLine(row.name,x+12,codeBottom+1,systemWidth-28,14,colors.muted);
        const knownTotal=row.flows.reduce((total,flow)=>total+(flow.percent ?? 0),0);
        const secondaryOnly=isLoneSecondaryRoom(row.flows);
        const threeActive=isThreeRoomActive(row.flows);
        const labels=trafficRoomLabels(row.flows);
        const complete=OpsData.flowAvailable(row);
        const barHeight=threeActive ? 9 : 7;
        const flowTop=complete ? rowTop+16 : text(row.flows.length?'占比待核实':'未返回机房流量',flowX,rowTop+11,flowWidth,14,colors.amber)+3;
        box(flowX,flowTop,flowWidth,barHeight,'#e6edf6',3);
        let segmentX=secondaryOnly ? flowX+flowWidth*(1-knownTotal/100) : flowX;
        const divider=threeActive ? 2 : 0;
        row.flows.forEach((flow,roomIndex)=>{
          // 合计超出 100% 时按相对份额排入条内；下面的数值仍保持上游原值。
          const rawWidth=flowWidth*(flow.percent ?? 0)/Math.max(100,knownTotal);
          const drawWidth=Math.max(0,rawWidth-(roomIndex < row.flows.length - 1 ? divider : 0));
          if(drawWidth>0)box(segmentX,flowTop,drawWidth,barHeight,trafficRoomColor(roomIndex,row.flows),2);
          segmentX+=rawWidth;
        });
        let flowBottom=flowTop+(complete?(threeActive?18:15):10);
        if(row.flows.length) {
          const columns=secondaryOnly ? 2 : threeActive ? 3 : Math.min(3,row.flows.length), cellWidth=(flowWidth-(columns-1)*12)/columns;
          for(let roomIndex=0;roomIndex<row.flows.length;roomIndex+=columns){
            const ends=[];
            row.flows.slice(roomIndex,roomIndex+columns).forEach((flow,column)=>{
              const cellX=flowX+(secondaryOnly?1:column)*(cellWidth+12);
              box(cellX,flowBottom+6,5,5,trafficRoomColor(roomIndex+column,row.flows),2);
              ends.push(text(labels[roomIndex+column]+' '+OpsData.formatPercent(flow.percent),cellX+12,flowBottom,cellWidth-12,15,colors.ink));
            });
            flowBottom=Math.max(...ends)+3;
          }
        }
        const rowHeight=Math.max(66,nameBottom-rowTop+10,flowBottom-rowTop+9);
        background.h=rowHeight;
        const stateX=x+w-stateWidth+8, stateY=rowTop+(rowHeight-28)/2;
        box(stateX,stateY,92,28,row.autoSwitch===false?'#fff2ce':row.autoSwitch===true?'#edf7f1':'#edf0f4',5);
        singleLine(row.autoSwitch===null?'未提供':row.autoSwitch?'开启':'关闭',stateX+13,stateY+4,70,15,row.autoSwitch===false?colors.amber:row.autoSwitch===true?colors.green:colors.muted,'500');
        top+=rowHeight;
        box(x,top-1,w,1,'#e7edf5',0);
      }
      return top;
    }).bottom+gap;
    const batchPanel=(x,top,w)=>panel(x,top,w,(px,py,pw)=>{
      const item=brief.batch;
      py=text('批次监控',px,py,pw,19,colors.ink,'500');
      if(item.status!=='ok')return text('数据待核实',px,py+10,pw,18,colors.amber);
      if(Array.isArray(item.data)){
        const batch=batchSummary(item.data);
        const detailRows=batch.rows.map(row=>({...row,detail:parseBatchAbnormalDetail(row.abnormal_detail || '')}));
        const rows=detailRows.slice().sort((a,b)=>Number(b.is_abnormal)-Number(a.is_abnormal)||Number(b.job_remains>0)-Number(a.job_remains>0)).slice(0,12);
        const identified=batchIssueTypes.map(type=>({...type,count:detailRows.reduce((total,row)=>total+(row.detail.groups.find(group=>group.key===type.key)?.count || 0),0)}))
          .filter(type=>type.count).map(type=>type.label+' '+type.count+' 个');
        const uncertainCount=detailRows.filter(row=>row.detail.hasUnparsed || row.detail.groups.some(group=>!group.count)
          || (row.is_abnormal && !row.detail.groups.length) || (!row.is_abnormal && !!row.abnormal_detail?.trim())).length;
        py=text('异常 '+batch.abnormalCount+' 组 · 未完成 '+batch.unfinishedCount+' 组 · 剩余 '+batch.remaining+' 批',px,py+12,pw,21,colors.ink,'600');
        py=text('已完成 '+batch.completedCount+' / '+batch.groupCount+' 组 · 含忽略明细 '+batch.ignoredCount+' 组 · 剩余数量已扣除忽略项',px,py+7,pw,16,colors.muted);
        if(identified.length)py=text('已识别：'+identified.join(' · '),px,py+7,pw,16,colors.ink);
        if(uncertainCount)py=text('还有 '+uncertainCount+' 组明细待核实，已识别数量可能不完整',px,py+7,pw,15,colors.amber);
        py+=15;
        const columns=[0,150,250,630,740], widths=[150,100,380,110,pw-740];
        box(px,py,pw,38,'#edf2f8',4);
        ['系统','机房','异常情况','未完成','忽略批次'].forEach((label,index)=>singleLine(label,px+columns[index]+10,py+9,widths[index]-20,16,colors.muted,'500'));
        py+=38;
        for(const [index,row] of rows.entries()){
          const background=box(px,py,pw,42,index%2?'#f5f8fc':'#ffffff',0);
          const issues=row.detail.groups.map(group=>group.label+' '+(group.count || '待核实'));
          if(row.detail.hasUnparsed || (row.is_abnormal && !issues.length))issues.push('明细待核实');
          if(!row.is_abnormal && row.abnormal_detail?.trim())issues.push('状态与描述不一致');
          const values=[row.system,row.region,issues.join(' · ') || '无异常',String(row.job_remains),row.ignoreMark?'有':'无'];
          const issueColor=issues.length?(row.detail.groups.some(group=>group.key==='failed' && group.count)?colors.red:colors.amber):colors.muted;
          const cellColors=[colors.ink,colors.muted,issueColor,row.job_remains===0?colors.green:colors.ink,row.ignoreMark?colors.amber:colors.muted];
          let bottom=py+42;
          values.forEach((value,column)=>{
            const draw=column===2?text:singleLine;
            const cellBottom=draw(value,px+columns[column]+10,py+10,widths[column]-20,column===2||column===3?15:16,cellColors[column],column===0?'500':'400');
            if(column===2)bottom=Math.max(bottom,cellBottom+10);
          });
          background.h=bottom-py;py=bottom;
        }
        if(batch.groupCount>rows.length)py=text('展示 '+rows.length+' / 共 '+batch.groupCount+' 组（异常优先，其次未完成），其余 '+(batch.groupCount-rows.length)+' 组见平台',px,py+10,pw,15,colors.muted);
        return text('异常类型分别统计 · 忽略明细归属各系统机房，完整名单见平台',px,py+12,pw,15,colors.muted);
      }
      py=text(OpsData.shortText(item.data.summary || '摘要未提供',120),px,py+12,pw,23,colors.ink,'600');
      for(const line of item.data.details.slice(0,3))py=text(OpsData.shortText(line,200),px,py+8,pw,17,colors.muted);
      if(item.data.details.length>3)py=text('其余 '+(item.data.details.length-3)+' 条详情见完整报表',px,py+8,pw,16,colors.muted);
      return py;
    });
    const changesPanel=(x,top,w)=>panel(x,top,w,(px,py,pw)=>{
      const item=brief.changes;
      py=text('变更交接',px,py,pw,19,colors.muted,'500');
      if(item.count===null)return text('数据待核实',px,py+12,pw,24,colors.amber);
      py=text(item.count+' 条',px,py+12,pw,27,stateColor(item.kind),'600');
      if(item.count===0)return text(item.message,px,py+10,pw,17,colors.muted);
      if(item.board && item.board.total){
        const t=item.board.totals || {};
        py=text('分类统计：变更 '+(t.change_count||0)+' · 发布 '+(t.release_count||0)+' ｜ 已完成 '+(t.completed_count||0)+' · 执行中 '+(t.in_progress_count||0)+' · 未开始 '+(t.not_started_count||0)+' ｜ 自动 '+(t.auto_count||0)+' · 人工 '+(t.manual_count||0),px,py+8,pw,15,colors.blue,'600');
        if(t.atom_total){
          py=text('原子进度：已完成 '+(t.atom_done||0)+' / 共 '+(t.atom_total||0)+'（执行中 '+(t.atom_running||0)+' · 待执行 '+(t.atom_pending||0)+(t.atom_failed?' · 失败 '+t.atom_failed:'')+'）',px,py+6,pw,15,colors.ink);
        }
        if(t.special_focus_count){
          const sp=[];
          if(t.key_org_count)sp.push('总行/网联/银联 '+t.key_org_count+' 单（总行 '+(t.head_office_count||0)+' / 网联 '+(t.nucc_count||0)+' / 银联 '+(t.unionpay_count||0)+'）');
          if(t.db_ddl_count)sp.push('数据库/大表DDL '+t.db_ddl_count+' 单');
          if(t.high_privilege_count)sp.push('高权申请 '+t.high_privilege_count+' 单');
          if(sp.length)py=text('重点高敏：'+sp.join(' · '),px,py+6,pw,15,colors.red,'600');
        }
        const activeSys=(item.board.core_systems || []).filter(s=>s.total_orders>0)
          .map(s=>s.system+'(变'+s.change_count+'/发'+s.release_count+'·原子'+s.atom_done+'/'+s.atom_total+')');
        if(activeSys.length){
          py=text('核心系统：'+activeSys.join(' · '),px,py+6,pw,14,colors.muted);
        }
        for(const hi of (item.board.in_progress_highlights || []).slice(0,2)){
          py=text('▶ '+hi.orderId+'（'+hi.system+'）：'+hi.current_step_summary,px,py+6,pw,15,colors.ink);
        }
      }
      for(const group of item.groups.filter(group=>group.count)) {
        py=text(group.label+' '+group.count+' 条｜自动化占比：'+automationLabel(group.stats),px,py+10,pw,17,colors.ink);
      }
      const empty=item.groups.filter(group=>!group.count).map(group=>group.label+' 0 条');
      return empty.length?text(empty.join(' · '),px,py+10,pw,16,colors.muted):py;
    });
    if(brief.batch.status==='ok' && Array.isArray(brief.batch.data)){
      y=batchPanel(margin,y,contentWidth).bottom+gap;
      if(brief.changes)y=changesPanel(margin,y,contentWidth).bottom+gap;
    } else if(brief.changes)y=pair(y,batchPanel,changesPanel);
    else y=batchPanel(margin,y,contentWidth).bottom+gap;
    if(brief.controls && (brief.controls.active_silences||0) > 0){
      y=panel(margin,y,contentWidth,(x,top,w)=>{
        top=text('告警屏蔽提醒',x,top,w,20,colors.ink,'600');
        const c=brief.controls;
        const warn=(c.overdue_silences||0)>0;
        return text('当前生效中告警屏蔽 '+(c.active_silences||0)+' 项（超期未解除 '+(c.overdue_silences||0)+' 项），接班请注意按计划解除。',x,top+8,w,17,warn?colors.red:colors.amber,'500');
      }).bottom+gap;
    }
    for(const [key,label] of Object.entries(infoTitles)) {
      const module=brief[key];
      if(!module) continue;
      y=panel(margin,y,contentWidth,(x,top,w)=>{
        top=text(label+(key!=='rights' && module.status==='ok'?' · '+module.data.length+' 条':''),x,top,w,21,colors.ink,'600');
        if(module.status!=='ok') return text('数据待核实',x,top+6,w,17,colors.amber);
        if(key==='rights') {
          top=text(rightsSummary(module.data),x,top+6,w,17,colors.ink);
          return text(systemCounts(module.data,6) || '本次无分系统统计记录',x,top+4,w,16,colors.muted);
        }
        if(!module.data.length) return text('本次无'+label,x,top+6,w,17,colors.muted);
        for(const row of module.data.slice(0,2)) {
          if(key==='alert_events' && Array.isArray(row.push_lines)) {
            // 旧快照的第三项为事件描述。
            for(const line of row.push_lines.slice(0,2)) top=text(line,x,top+6,w,17,colors.ink);
            continue;
          }
          top=text(row.summary_line,x,top+6,w,17,colors.ink);
          if(row.impact_preview) top=text('影响：'+row.impact_preview,x,top+3,w,16,colors.muted);
        }
        return module.data.length>2 ? text('另有 '+(module.data.length-2)+' 条，见平台。',x,top+6,w,15,colors.muted) : top;
      }).bottom+gap;
    }
    y=panel(margin,y,contentWidth,(x,top,w)=>{
      const item=brief.todos;
      top=text(item.count===null?'当前待办 · 总数待核实':'当前待办 · '+item.count+' 条',x,top,w,23,item.count===null?colors.amber:colors.ink,'600');
      top=text(item.selectionLabel,x,top+8,w,16,colors.muted);
      top=text(item.displayNote,x,top+6,w,16,colors.muted);
      if(item.selectionWarning)top=text(item.selectionWarning,x,top+6,w,16,colors.amber);
      if(!item.items.length){
        if(item.count===null)return top;
        return text(item.selectionWarning?'没有可展示的已选待办':item.message,x,top+14,w,19,colors.muted);
      }
      top+=20;
      item.items.forEach((row,index)=>{
        if(index){box(x,top-10,w,1,'#e6ebf2',0);top+=8;}
        text(String(index+1).padStart(2,'0'),x,top+3,30,15,colors.blue,'600');
        top=text(row.title,x+38,top,w-38,19,colors.ink,'500');
        top=text(row.label+'  ·  责任人：'+row.owner,x+38,top+9,w-38,16,colors.muted)+22;
      });
      return top-16;
    }).bottom+24;
    y=text(brief.footer,margin,y,contentWidth,15,colors.muted)+30;
    canvas.width=width;canvas.height=Math.ceil(y);
    ctx.fillStyle='#eef2f7';ctx.fillRect(0,0,width,canvas.height);ctx.textBaseline='top';
    for(const cmd of commands){
      if(cmd.type==='box'){
        ctx.fillStyle=cmd.fill;ctx.beginPath();ctx.roundRect(cmd.x,cmd.y,cmd.w,cmd.h,cmd.radius);ctx.fill();
      } else {ctx.font=cmd.font;ctx.fillStyle=cmd.color;ctx.fillText(cmd.text,cmd.x,cmd.y);}
    }
    return canvas.toDataURL('image/png');
  }
  return {render};
})();

export default OpsBriefImage;
