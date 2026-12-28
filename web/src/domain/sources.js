import {infoTitles} from './handover-info.js';
import {normalizeBatchRows} from './batch.js';
import {compareTrafficFlows} from './traffic-layout.js';

const statuses = ['ok', 'unconfigured', 'no_data', 'error'];
const isRecord = value => !!value && typeof value === 'object' && !Array.isArray(value);
const suppliedText = value => typeof value === 'string' ? value.trim() : '';

export const sourceLabel = source => ({sample:'演示样例', upstream:'正式接口'})[source] || '来源未提供';
export const modeLabel = mode => ({demo:'演示模式', production:'生产模式'})[mode] || '模式未提供';
export const statusLabel = status => ({ok:'已获取', unconfigured:'未接入', no_data:'无数据待核实', error:'获取失败'})[status] || '状态未提供';
export function modeFromRecord(record) {
  const mode = record?.snapshot?.runtime_mode ?? record?.runtime_mode;
  return ['demo', 'production'].includes(mode) ? mode : 'unknown';
}

export function sourceState(value, mode, label = '数据') {
  if (!isRecord(value)) return {status:'unconfigured', source:null, message:label+'来源未接入', time_window:null};
  const source = ['sample', 'upstream'].includes(value.source) ? value.source : null;
  let status = statuses.includes(value.status) ? value.status : 'unknown';
  let message = suppliedText(value.message);
  if (source === 'sample' && mode !== 'demo') {
    status = 'error';
    message = '来源为演示样例，当前模式不展示这份数据';
  } else if (status === 'ok' && !source) {
    status = 'unknown';
    message = '数据来源未提供，暂不能判断采集结果';
  }
  return {status, source, message:message || label+'：'+statusLabel(status), time_window:value.time_window || null};
}

export function coreSourceState(record, key) {
  return sourceState(record?.snapshot?.requests?.find(item => item.key === key), modeFromRecord(record));
}

const percentage = value => typeof value === 'number' && Number.isFinite(value) && value >= 0 && value <= 100 ? value : null;
export const formatPercent = value => percentage(value) === null ? '未提供' : value+'%';
export function flowAvailable(row) {
  const values = Array.isArray(row.flows) ? row.flows.map(flow => flow.percent) : [row.east, row.west];
  return values.length > 0 && values.every(value => percentage(value) !== null)
    // 接受上游百分比四舍五入造成的 0.01 个百分点偏差。
    && Math.abs(values.reduce((total,value) => total+value,0)-100)<=0.01+1e-9;
}

function onlineRow(row) {
  const data = {
    code:suppliedText(row.code) || '编号未提供',
    name:suppliedText(row.name) || '系统名称未提供',
    autoSwitch:typeof row.autoSwitch === 'boolean' ? row.autoSwitch : null,
    flows:[],
  };
  if (!('flows' in row)) {
    // 旧快照的固定字段使用当时的机房标签；没有返回的字段不新增机房。
    for (const [field,room] of [['east','机房A'],['west','机房B']]) {
      if (!(field in row)) continue;
      data[field] = percentage(row[field]);
      data.flows.push({room,percent:data[field]});
    }
    return data;
  }
  if (!Array.isArray(row.flows)) return null;
  const rooms = new Set();
  for (const flow of row.flows) {
    if (!isRecord(flow)) return null;
    const room = suppliedText(flow.room);
    if (!room || rooms.has(room) || (flow.percent !== null && percentage(flow.percent) === null)) return null;
    rooms.add(room);
    data.flows.push({room,percent:flow.percent});
  }
  data.flows.sort(compareTrafficFlows);
  return data;
}

function supplementalModule(raw, key, mode) {
  const label = key === 'online' ? '交易流量监控' : '批次监控';
  const result = {...sourceState(raw, mode, label), data:null};
  if (result.status !== 'ok') return result;
  if (raw.data == null || (Array.isArray(raw.data) && raw.data.length === 0)) {
    return {...result, status:'no_data', message:label+'未返回可用数据，待核实'};
  }
  if (key === 'online') {
    if (!Array.isArray(raw.data) || raw.data.some(row => !isRecord(row))) {
      return {...result, status:'error', message:'联机数据结构无效，待核实'};
    }
    const data = raw.data.map(onlineRow);
    if (data.includes(null)) return {...result, status:'error', message:'机房流量数据结构无效，待核实'};
    return {...result,data};
  }
  if (Array.isArray(raw.data)) {
    const data = normalizeBatchRows(raw.data);
    return data ? {...result, data} : {...result, status:'error', message:'批次监控数据结构无效，待核实'};
  }
  if (!isRecord(raw.data) || typeof raw.data.summary !== 'string' || !Array.isArray(raw.data.details)
    || raw.data.details.some(item => typeof item !== 'string')) {
    return {...result, status:'error', message:'批次监控数据结构无效，待核实'};
  }
  if (!raw.data.summary.trim() && !raw.data.details.some(item => item.trim())) {
    return {...result, status:'no_data', message:'批次监控未返回可用内容，待核实'};
  }
  return {...result, data:{summary:raw.data.summary, details:[...raw.data.details]}};
}

export function supplementalFromRecord(record) {
  const mode = modeFromRecord(record), raw = record?.snapshot?.supplemental;
  const modules = {online:supplementalModule(raw?.online, 'online', mode), batch:supplementalModule(raw?.batch, 'batch', mode)};
  for (const [key,label] of Object.entries(infoTitles)) {
    if (!raw || !(key in raw)) continue;
    const state = sourceState(raw[key], mode, label);
    const rows = raw[key]?.data;
    if (key === 'rights') {
      const valid = isRecord(rows) && Array.isArray(rows.orders) && rows.orders.every(row =>
        isRecord(row) && suppliedText(row.id) && suppliedText(row.number)) && isRecord(rows.systems)
        && Object.entries(rows.systems).every(([name,count]) => suppliedText(name) && Number.isSafeInteger(count) && count >= 0);
      modules[key] = state.status === 'ok' && !valid
        ? {...state,status:'error',message:label+'返回结构无效，待核实',data:null}
        : {...state,data:state.status === 'ok' ? rows : null};
      continue;
    }
    if (state.status === 'ok' && (!Array.isArray(rows) || rows.some(row => !isRecord(row) || !suppliedText(row.summary_line)))) {
      modules[key] = {status:'error',source:state.source,message:label+'返回结构无效，待核实',data:null};
    } else {
      modules[key] = {...state,row_count:raw[key]?.row_count,data:state.status === 'ok' ? rows : null};
    }
  }
  return modules;
}
