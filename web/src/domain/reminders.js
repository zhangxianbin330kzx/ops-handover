export const reminderIntervals = [5, 10, 15, 30, 60];

export function reminderContactError(name, mobile) {
  name=name.trim();mobile=mobile.trim();
  if(!name && !mobile)return '';
  if(!name || !mobile)return '请同时填写固定联系人的姓名和手机号，或全部留空。';
  if(name.length>60 || /[\u0000-\u001f\u007f]/.test(name))return '联系人姓名最多 60 字，不能包含换行或控制字符。';
  if(mobile.length>32 || !/^\+?[0-9]+$/.test(mobile))return '联系人手机号须为数字，可带开头的 + 号。';
  return '';
}

export function reminderMinutes(value) {
  if (typeof value !== 'number' && typeof value !== 'string') return null;
  if (typeof value === 'string' && !/^[0-9]+$/.test(value.trim())) return null;
  const minutes = Number(value);
  return Number.isInteger(minutes) && minutes >= 1 && minutes <= 1440 ? minutes : null;
}

export function reminderWorkerText(worker) {
  return {running:'未确认提醒任务：在线', stale:'未确认提醒任务：运行状态更新超时', not_started:'未确认提醒任务：未收到运行状态'}[worker?.status] || '未确认提醒任务：状态待核实';
}

export function reminderCountdown(value, now) {
  const due = Date.parse(value);
  if (!Number.isFinite(due)) return '时间待核实';
  const seconds = Math.max(0, Math.ceil((due - now) / 1000));
  if (!seconds) return '等待后台处理';
  return Math.floor(seconds / 60) + ' 分 ' + String(seconds % 60).padStart(2, '0') + ' 秒后';
}
