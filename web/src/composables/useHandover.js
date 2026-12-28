import {computed, ref, shallowRef} from 'vue';
import {request} from '../api.js';
import {modelFromRecord, renderImage, shiftOf} from '../domain/handover.js';
import D from '../domain/ops-data.js';
import {receiptStatus} from '../domain/delivery.js';
import {reasonError} from '../domain/reason-validation.js';

export function useHandover() {
  const record = shallowRef(null), options = ref(null), history = ref([]), pushSettings = ref(null), reminderSettings = ref(null), collectionSettings = ref(null), retentionSettings = ref(null);
  const historyTrash = ref(false), historyStale = ref(false), historyReview = shallowRef(null);
  const busy = ref(false), error = ref(''), info = ref('');
  const context = ref('current'), page = ref('work');
  const isHistory = computed(() => context.value === 'history');
  let route = window.location.hash;
  const day = ref(''), handover = ref('morning'), failureMode = ref('success');
  const pendingCreates = new Map();
  const model = computed(() => modelFromRecord(record.value));
  const shift = computed(() => record.value ? shiftOf(record.value) : 'N');
  const demoEnabled = computed(() => options.value?.runtime_mode === 'demo' && D.modeFromRecord(record.value) === 'demo');
  const editable = computed(() => !!record.value && !isHistory.value && !busy.value && ['DRAFT','REJECTED'].includes(record.value.phase));
  const failures = computed(() => record.value ? [...D.keysForShift(shift.value, record.value),'duty'].map(key => {
    const request = record.value.snapshot.requests.find(item => item.key === key);
    return {...request,key,label:request?.label || ({duty:'值班人员',inspection:'应用监控巡检',alerts:'大屏监控',changes:'变更交接',todos:'待办事项'})[key],...D.coreSourceState(record.value,key)};
  }).filter(item => item.status !== 'ok') : []);
  const gapSources = computed(() => failures.value.some(item => item.key==='duty') ? [] : failures.value);
  const blockingFailures = computed(() => failures.value.filter(item =>
    item.key==='duty' || !record.value.collection_exceptions?.[item.key]?.trim()));
  const missingReasons = computed(() => {
    if (record.value?.exception_gate_active === false) return [];
    const validate = ['DRAFT','REJECTED'].includes(record.value?.phase);
    return (record.value?.exception_items || []).filter(item => !item.reason?.trim() || (validate && reasonError(item.reason)));
  });
  const peopleBlock = computed(() => record.value && ['outgoing','incoming'].some(role => record.value.people?.[role]?.kind !== 'ok')
    ? '请选择有效的交班人和接班人。' : '');
  function receiptBlock(kind) {
    const task = record.value?.deliveries?.[kind], status = task?.status;
    const label = kind === 'brief' ? '图片简报' : '文字通知';
    if (status === 'sending') return label+'正在发送，请等候本轮回执。';
    if (status === 'unknown') return label+'发送结果未知，请先核实回执。';
    if (status === 'success' && !receiptStatus(task)) return label+'缺少有效回执，请先核实发送结果。';
    return '';
  }
  const handoverBlock = computed(() => {
    if (blockingFailures.value.length) return gapSources.value.length ? '部分数据未采集成功，请重新采集或填写异常说明。' : '排班采集未成功，请重新采集后交班。';
    if (peopleBlock.value) return peopleBlock.value;
    if (missingReasons.value.length) return '还有 '+missingReasons.value.length+' 项异常需填写或补充具体原因说明。';
    if (record.value?.phase === 'READY') return receiptBlock('brief') || receiptBlock('notice');
    return '';
  });
  const canSubmit = computed(() => !!record.value && !isHistory.value && !busy.value && !handoverBlock.value && ['DRAFT','REJECTED','READY'].includes(record.value.phase));

  let imageCache = null;
  async function summary(id) { accept(await request('/handovers/' + id + '/summary')); }
  function briefImage() {
    const {id, revision} = record.value;
    if (imageCache?.id === id && imageCache.revision === revision) return imageCache.promise;
    const cached = {id, revision};
    imageCache = cached;
    // 图片内容只依赖不可变采集版本；预览和推送共用读取及渲染结果。
    cached.promise = request('/handovers/' + encodeURIComponent(id) + '/versions/' + revision).then(renderImage).catch(failure => {
      if (imageCache === cached) imageCache = null;
      throw failure;
    });
    return cached.promise;
  }

  function accept(value) {
    record.value = value;
    day.value = value.handover_date; handover.value = value.handover;
  }

  function setRoute(value) {
    route = value;
    window.history.replaceState(null, '', value);
  }
  function restoreRoute() { setRoute(route); }

  async function run(action, message = '', recover = false, verifiedAfterRecovery) {
    if (busy.value) return false;
    busy.value = true; error.value = ''; info.value = '';
    try {
      await action();
      if (message) info.value = message;
      return true;
    } catch (failure) {
      error.value = failure.message;
      // 变更请求超时/响应丢失时先读取已保存状态，不在客户端伪造回滚或自动重发。
      if (recover && record.value) {
        try {
          await summary(record.value.id);
          if (['NETWORK','TIMEOUT','RESPONSE_READ_ERROR'].includes(failure.code) && verifiedAfterRecovery?.()) {
            error.value = ''; info.value = message; return true;
          }
        }
        catch { /* 保留当前画面和原始错误，绝不替换成空成功。 */ }
      }
      return false;
    } finally { busy.value = false; }
  }

  async function createRecord(selectedDay, direction, scenario = 'sample') {
    const key = [selectedDay,direction,scenario].join('|');
    if (!pendingCreates.has(key)) pendingCreates.set(key, crypto.randomUUID());
    const value = await request('/handovers?compact=true', {method:'POST', body:{request_id:pendingCreates.get(key),handover_date:selectedDay,handover:direction,scenario}});
    accept(value);
    pendingCreates.delete(key);
    context.value = 'test'; page.value = 'work';
    failureMode.value = 'success';
    setRoute('#test/' + encodeURIComponent(value.id));
  }

  async function current(direction) {
    const value = await request('/handovers/current', {method:'POST', body:direction ? {handover:direction} : {}});
    accept(value);
    context.value = 'current'; page.value = 'work';
    failureMode.value = 'success';
    setRoute(direction ? '#current/' + direction : '#current');
    await refreshMaintenanceRecord();
  }

  async function historical(id, testing = false) {
    await summary(encodeURIComponent(id));
    context.value = testing && demoEnabled.value && options.value?.test_tools_enabled && !record.value.is_current ? 'test' : 'history';
    page.value = 'work'; failureMode.value = 'success';
    setRoute('#' + (context.value === 'test' ? 'test' : 'history') + '/' + encodeURIComponent(id));
    await refreshMaintenanceRecord();
  }

  async function historyList(deleted = false) {
    historyStale.value = true;
    const values = await request('/handovers' + (deleted ? '?deleted=true' : ''));
    history.value = values; record.value = null;
    historyTrash.value = deleted; historyStale.value = false; historyReview.value = null;
    context.value = 'history'; page.value = 'history';
    setRoute(deleted ? '#history/trash' : '#history');
  }

  async function initialize() {
    return run(async () => {
      options.value = await request('/options');
      if (!record.value) { day.value = options.value.today; handover.value = options.value.default_handover; }
      const hash = window.location.hash;
      if (!hash || hash === '#' || hash === '#current') return current();
      if (hash === '#current/morning' || hash === '#current/evening') return current(hash.split('/')[1]);
      if (hash === '#history') return historyList();
      if (hash === '#history/trash') return historyList(true);
      if (hash === '#settings') return settingsPage();
      if (hash === '#issues') return openStandalonePage('issues');
      if (hash === '#controls') return openStandalonePage('controls');
      if (hash === '#analytics') return openStandalonePage('analytics');
      const match = hash.match(/^#(history|test)\/([^/]+)$/);
      if (match) return historical(decodeURIComponent(match[2]), match[1] === 'test');
      // Existing record bookmarks now open in the separate read-only history view.
      if (/^#[^/]+$/.test(hash)) return historical(decodeURIComponent(hash.slice(1)));
      throw new Error('交接地址无效，请返回本次交接或历史记录。');
    });
  }

  function enterCurrent(direction) {
    return run(async () => {
      options.value = await request('/options');
      await current(direction);
    });
  }
  function setPage(value) {
    if (!busy.value && record.value && ['work','check'].includes(value)) page.value = value;
  }
  function write(action, message = '', verifiedAfterRecovery) {
    if (isHistory.value) {
      error.value = '历史记录仅供查看，请返回本次交接继续处理。';
      return Promise.resolve(false);
    }
    if (!record.value) { error.value = '请先进入本次交接。'; return Promise.resolve(false); }
    return run(action, message, true, verifiedAfterRecovery);
  }

  async function mutate(path, method = 'POST', fields = {}) {
    const value = await request('/handovers/' + record.value.id + path + '?compact=true', {method,body:{expected_version:record.value.version,...fields}});
    accept(value);
  }

  function maintenanceRefreshable() {
    const current = record.value, module = current?.snapshot?.supplemental?.maintenance;
    return !!current && !isHistory.value && module?.status === 'ok' && (module.row_count ?? module.data?.length) > 0 &&
      (current.phase === 'REJECTED' ||
       ['DRAFT','READY'].includes(current.phase) && !Object.values(current.deliveries || {}).some(Boolean));
  }
  async function refreshMaintenanceRecord() {
    if (!maintenanceRefreshable()) return;
    const revision = record.value.revision;
    await mutate('/refresh-maintenance');
    if (record.value.revision !== revision) {
      info.value = '维护通告已按交接当天和当前时间更新，请重新核对预览。' +
        (record.value.notice_customized ? '已保留人工编辑的正文，请核对其中的维护内容。' : '');
    }
  }
  function refreshMaintenance() { return run(refreshMaintenanceRecord, '', true); }

  function load(id) { return run(() => historical(id)); }
  function create(scenario='demo30') {
    if (options.value?.runtime_mode !== 'demo' || !options.value?.test_tools_enabled) {
      error.value = '此环境未启用联调测试入口。';
      return Promise.resolve(false);
    }
    return write(() => createRecord(options.value.today, handover.value, scenario), '已创建独立的联调测试记录。');
  }
  function openStandalonePage(name) {
    record.value = null;
    page.value = name;
    setRoute('#' + name);
  }
  function loadStandalonePage(name) { return run(async () => openStandalonePage(name)); }
  function refresh(scenario) { return write(() => mutate('/recollect','POST',scenario?{scenario}:{}), '已保存新采集版本，补充事项、有效人员与匹配的异常原因已保留。'); }
  function recollectModule(module) {
    return write(() => mutate('/recollect-module','POST',{module}), '该模块已重新采集，其余模块与已填原因已保留。');
  }
  function reject(category, reason) {
    return write(() => mutate('/reject','POST',{category, reason}), '已退回给交班人补充修正，本轮未确认提醒已停止。');
  }
  function resolveDelivery(kind, task_id, resolution, note) {
    return write(() => mutate('/deliveries/' + kind + '/resolve','POST',{task_id, resolution, note}),
      resolution === 'confirmed_sent' ? '已人工确认推送送达。' : '已标记未送达，可重新推送。');
  }
  function resumeReminder(note) {
    return write(async () => {
      await request('/handovers/' + record.value.id + '/reminder/resume', {method:'POST', body:{expected_version:record.value.version, note}});
      await summary(record.value.id);
    }, '未确认提醒已恢复计时。');
  }
  async function reloadCurrentSummary() {
    if (record.value?.id) await summary(record.value.id);
  }
  async function loadDiff() {
    if (!record.value?.id) return null;
    return request('/handovers/' + encodeURIComponent(record.value.id) + '/diff');
  }
  async function loadBriefing() {
    if (!record.value?.id) return null;
    return request('/handovers/' + encodeURIComponent(record.value.id) + '/briefing');
  }
  async function draftReason(item_id) {
    if (!record.value?.id) return null;
    return request('/handovers/' + encodeURIComponent(record.value.id) + '/assistant/draft-reason', {method:'POST', body:{item_id}});
  }
  async function loadSimilarHistory(system = '', q = '') {
    if (!record.value?.id) return {items:[]};
    const qs = new URLSearchParams({system: system || '', q: q || ''});
    return request('/handovers/' + encodeURIComponent(record.value.id) + '/similar-history?' + qs);
  }
  function applyCollection(pending) {
    if (context.value !== 'current' || !pending?.cache_id || !record.value?.is_current ||
      pending.record_id !== record.value.id || pending.record_version !== record.value.version) {
      error.value = '交接内容已变化，请重新查看新数据提示。';
      return Promise.resolve(false);
    }
    return write(() => mutate('/apply-collection','POST',{cache_id:pending.cache_id}), '已更新交接数据；请按新数据重新填写异常原因并核对。');
  }
  function saveDraft(changes) {
    if (!demoEnabled.value && (changes.advice_state != null || changes.manuals?.some(item => item.source === 'AI 演示'))) {
      error.value = '当前模式不支持演示 AI 建议。';
      return Promise.resolve(false);
    }
    return write(() => mutate('', 'PATCH', {picks:record.value.picks,manuals:record.value.manuals,advice_state:record.value.advice_state,...changes}), '交接内容已保存。');
  }
  function pick(role, key) { return saveDraft({picks:{...record.value.picks,[role]:key}}); }
  function saveCollectionExceptions(changes, expectedVersion) {
    const id = record.value.id;
    const verified = () => record.value?.id===id && Object.entries(changes).every(([key,note]) =>
      (record.value.collection_exceptions?.[key] || '') === note);
    return write(() => mutate('', 'PATCH', {collection_exceptions:changes,expected_version:expectedVersion}),
      Object.values(changes).some(Boolean) ? '采集异常说明已保存，可继续核对交班预览。' : '采集异常说明已撤销。', verified);
  }
  function saveManualTodo(todo, expectedVersion) {
    const before = record.value;
    const manuals = before.manuals.some(item => item.id===todo.id)
      ? before.manuals.map(item => item.id===todo.id ? todo : item) : [...before.manuals,todo];
    const verified = () => record.value?.id===before.id && record.value.manuals.some(item =>
      item.id===todo.id && Object.keys(todo).every(key => item[key]===todo[key]));
    return write(() => mutate('', 'PATCH', {manuals,expected_version:expectedVersion}), '交接内容已保存。', verified);
  }
  async function saveExceptionReasons(changes) {
    const saved = await write(() => mutate('', 'PATCH', {exception_reasons:changes}), '异常原因说明已保存。');
    if (!saved && error.value) throw new Error(error.value);
    return saved;
  }

  async function deliver(kind) {
    const delivery = record.value.deliveries[kind];
    const payload = {failure_mode:failureMode.value};
    if (kind === 'brief' && !delivery) payload.image = await briefImage();
    await mutate('/deliveries/' + kind, 'POST', payload);
    if (!receiptStatus(record.value.deliveries[kind])) throw new Error('本轮推送未取得有效回执，请核实发送进度。');
  }
  function verifyPush(kinds, phase, round) {
    const before = record.value;
    return () => before && record.value?.id === before.id && record.value.revision === before.revision &&
      record.value.round === round && record.value.phase === phase && kinds.every(kind => receiptStatus(record.value.deliveries[kind]));
  }
  function push(kind) {
    if (record.value && !isHistory.value && (kind !== 'notice' || !['REJECTED','CONFIRMED','CONFIRMED_WITH_NOTE'].includes(record.value.phase))) {
      error.value = '请从交班预览确认推送图片和文字。';
      return Promise.resolve(false);
    }
    const verified = verifyPush(['notice'],record.value?.phase,record.value?.round);
    return write(async () => {
      const block = receiptBlock('notice');
      if (block) throw new Error(block);
      if (record.value.deliveries.notice?.status !== 'success') await deliver('notice');
      if (!verified()) throw new Error('通知状态已变化，请核实本轮回执。');
    }, '', verified);
  }
  function handoverWrite(action, message, verifiedAfterRecovery) {
    if (!isHistory.value && handoverBlock.value) {
      error.value = handoverBlock.value;
      return Promise.resolve(false);
    }
    return write(action,message,verifiedAfterRecovery);
  }
  function submit() {
    const round = record.value?.round + (record.value?.phase === 'READY' ? 0 : 1);
    const verified = verifyPush(['brief','notice'],'PENDING_CONFIRM',round);
    return handoverWrite(async () => {
      if (['DRAFT','REJECTED'].includes(record.value.phase) || maintenanceRefreshable()) await mutate('/submit');
      if (record.value.phase !== 'READY') throw new Error('这条记录当前不在待发送交班阶段。');
      for (const kind of ['brief','notice']) {
        if (record.value.deliveries[kind]?.status === 'success') continue;
        const block = receiptBlock(kind);
        if (block) throw new Error(block);
        await deliver(kind);
      }
      if (!verified()) throw new Error('交班结果待核实，请刷新后查看本轮回执。');
    }, '', verified);
  }
  function prepareSubmit() { return handoverWrite(() => mutate('/submit'), '本轮已准备，请核对图片和文字后确认推送。'); }
  function saveNotice(fields) { return write(() => mutate('/notice', 'PUT', fields), fields.content===null?'已恢复自动生成的消息。':'消息正文已保存，推送时使用此版本。'); }
  async function checkMutation(path, method, fields) {
    const value = await request('/handovers/' + record.value.id + path + '?compact=true', {method,body:{expected_version:record.value.version,...fields}});
    const current=record.value;
    const groups=Object.fromEntries(Object.entries(current.summary.groups).map(([key,group])=>[key,{...group,...value.progress.groups[key]}]));
    accept({...current,version:value.version,checks:{...current.checks,...value.checks},notes:{...current.notes,...value.notes},summary:{...current.summary,...value.progress,groups}});
  }
  function check(item_id, fields) { return write(() => checkMutation('/checks','PATCH',{item_id,...fields})); }
  function bulk(item_ids, checked) { return write(() => checkMutation('/checks/bulk','POST',{group:'all',item_ids,checked})); }
  function bulkModule(group, count) { return write(() => checkMutation('/checks/bulk','POST',{group,checked:true,module_count:count})); }
  function confirm() {
    if (!isHistory.value && peopleBlock.value) {
      error.value = peopleBlock.value;
      return Promise.resolve(false);
    }
    return write(async () => {
      accept(await request('/handovers/' + record.value.id + '/confirm?compact=true', {
        method:'POST', body:{expected_version:record.value.version},
      }));
    }, '交接确认已保存，可推送闭环通知。');
  }
  function loadHistory(deleted = false) { return run(() => historyList(deleted === true)); }
  function historyManageAllowed(row, action) {
    return row && (action === 'restore' ? !!row.deleted_at : !row.deleted_at && row.can_delete === true);
  }
  function prepareHistoryManagement(ids) {
    if (busy.value) return false;
    historyReview.value = null;
    error.value = ''; info.value = '';
    if (page.value !== 'history' || context.value !== 'history' || historyStale.value) {
      error.value = '请先刷新历史列表，再选择需要管理的记录。'; return false;
    }
    if (!Array.isArray(ids) || !ids.length || ids.length > 100 || new Set(ids).size !== ids.length) {
      error.value = '请手动选择 1—100 条记录。'; return false;
    }
    const action = historyTrash.value ? 'restore' : 'trash';
    const rows = ids.map(id => history.value.find(row => row.id === id));
    if (rows.some(row => !historyManageAllowed(row,action) || !Number.isInteger(row.version))) {
      error.value = '所选记录已变化或暂不能操作，请刷新后重新选择。'; return false;
    }
    historyReview.value = {action,records:rows.map(row => ({id:row.id,expected_version:row.version,
      handover_date:row.handover_date,handover:row.handover,phase_label:row.phase_label}))};
    return true;
  }
  function cancelHistoryManagement() { if (!busy.value) historyReview.value = null; }
  function manageHistory() {
    if (busy.value) return Promise.resolve(false);
    const review = historyReview.value, deleted = historyTrash.value;
    if (page.value !== 'history' || context.value !== 'history' || historyStale.value || !review?.records.length
      || review.action !== (deleted ? 'restore' : 'trash') || review.records.some(item => {
        const current = history.value.find(row => row.id === item.id);
        return !historyManageAllowed(current,review.action) || current.version !== item.expected_version;
      })) {
      historyReview.value = null;
      error.value = '确认内容已失效，请刷新列表并重新选择、确认。';
      return Promise.resolve(false);
    }
    const label = review.action === 'restore' ? '恢复' : '移入回收站';
    return run(async () => {
      try {
        await request('/handovers/manage', {method:'POST',body:{action:review.action,
          records:review.records.map(({id,expected_version}) => ({id,expected_version}))}});
      } catch (failure) {
        historyReview.value = null;
        // 超时或冲突后只刷新结果，要求重新选择和确认，绝不重发管理请求。
        try { await historyList(deleted); } catch { historyStale.value = true; }
        throw failure;
      }
      historyReview.value = null;
      try { await historyList(deleted); }
      catch { throw new Error('记录已' + label + '，但列表刷新失败，请手动刷新后核对。'); }
    }, '已' + label + ' ' + review.records.length + ' 条记录。' + (deleted ? '未自动恢复提醒，也未发送消息。' : '可在回收站恢复；已发送消息不会撤回。'));
  }
  async function settingsPage() {
    const [push, reminders, collection, retention] = await Promise.all([request('/settings/push'),request('/settings/reminders'),request('/settings/collection'),request('/settings/retention')]);
    pushSettings.value = push; reminderSettings.value = reminders; collectionSettings.value = collection; retentionSettings.value = retention;
    record.value = null; page.value = 'settings';
    setRoute('#settings');
  }
  function loadPushSettings() { return run(settingsPage); }
  function savePushSettings(value) {
    return run(async () => {
      pushSettings.value = await request('/settings/push', {method:'PUT', body:value});
      options.value = {...options.value, push_group:pushSettings.value.group_id, push_mode:pushSettings.value.push_mode};
    }, '默认推送群已保存，未发送任何消息。');
  }
  function saveReminderSettings(value) {
    const scheduleChanged=value.enabled!==reminderSettings.value.enabled || value.interval_minutes!==reminderSettings.value.interval_minutes;
    const savedMessage=!value.enabled?'未确认提醒已关闭，未发送任何消息。':scheduleChanged
      ? '提醒设置已保存，等待中的交接将从现在重新计时；未立即发送消息。'
      : '固定联系人已更新，提醒次数和计时不变；未立即发送消息。';
    return run(async () => {
      reminderSettings.value = await request('/settings/reminders', {method:'PUT', body:value});
    }, savedMessage);
  }
  function saveCollectionSettings(value) {
    return run(async () => {
      collectionSettings.value = await request('/settings/collection', {method:'PUT', body:value});
    }, value.enabled?'采集设置已保存，新数据到达后会提示更新。':'自动采集已关闭。');
  }
  function saveRetentionSettings(value) {
    return run(async () => {
      retentionSettings.value = await request('/settings/retention', {method:'PUT', body:value});
    }, value.enabled?'保留周期已保存，到期记录将在后台清理。':'自动清理已关闭。');
  }

  return {record,options,history,historyTrash,historyStale,historyReview,pushSettings,reminderSettings,collectionSettings,retentionSettings,busy,error,info,day,handover,failureMode,model,shift,editable,failures,gapSources,blockingFailures,missingReasons,handoverBlock,canSubmit,context,page,isHistory,demoEnabled,
    initialize,enterCurrent,setPage,restoreRoute,briefImage,load,create,refresh,recollectModule,reject,resolveDelivery,resumeReminder,reloadCurrentSummary,loadDiff,loadBriefing,draftReason,loadSimilarHistory,loadStandalonePage,applyCollection,refreshMaintenance,saveDraft,saveCollectionExceptions,pick,saveManualTodo,saveExceptionReasons,push,submit,prepareSubmit,saveNotice,check,bulk,bulkModule,confirm,loadHistory,prepareHistoryManagement,cancelHistoryManagement,manageHistory,loadPushSettings,savePushSettings,saveReminderSettings,saveCollectionSettings,saveRetentionSettings};
}
