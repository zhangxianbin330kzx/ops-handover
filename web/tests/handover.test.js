import {test} from 'node:test';
import assert from 'node:assert/strict';
import D from '../src/domain/ops-data.js';
import {imageSummary, itemRows, modelFromRecord, renderImage, shiftOf, timeText} from '../src/domain/handover.js';

const aPost = {userName:'张三',userAccount:'example_user_01',teamName:'运维团队-值班A岗'};
const dispatch = {userName:'李四',userAccount:'example_user_02',teamName:'运维团队-值班调度'};
const incoming = {userName:'王五',userAccount:'example_user_03',teamName:'运维团队-值班A岗'};

function record(handover = 'morning') {
  const morning = handover === 'morning';
  return structuredClone({
    handover, handover_date:'2027-01-01', revision:3, picks:{}, manuals:[], runtime_mode:'demo',
    snapshot:{
      fetched_at:'2027-01-01T00:30:00Z', source:'sample', runtime_mode:'demo',
      requests:[...(morning?['inspection','alerts','todos']:['inspection','alerts','changes','todos']),'duty'].map(key=>({key,status:'ok',source:'sample'})),
      raw:{inspection:[],alerts:[],todos:[],...(morning ? {} : {changes:[]})},
      duty:{
        handover, handover_date:'2027-01-01',
        outgoing:{duty_date:morning?'2026-12-31':'2027-01-01',shift:morning?'night_shift':'day_shift',person:aPost,members:[aPost,dispatch],note:''},
        incoming:{duty_date:'2027-01-01',shift:morning?'day_shift':'night_shift',person:incoming,members:[incoming],note:''},
      },
    },
  });
}

// These tests cover mapping of plain text only. Browser checks cover DOM parsing
// and canvas rendering; this adapter must not claim to sanitize arbitrary HTML.
function plainTextParser(t) {
  const previous = Object.getOwnPropertyDescriptor(globalThis, 'DOMParser');
  Object.defineProperty(globalThis, 'DOMParser', {configurable:true,value:class {
    parseFromString(value) {
      assert.doesNotMatch(value, /[<>]/);
      return {body:{textContent:value},querySelectorAll:()=>[]};
    }
  }});
  t.after(() => {
    if (previous) Object.defineProperty(globalThis, 'DOMParser', previous);
    else delete globalThis.DOMParser;
  });
}

test('no loaded record remains pending, distinct from successful empty data', () => {
  const pending = modelFromRecord(null);
  assert.equal(pending.pending, true);
  assert.equal(D.state(pending,'inspection').kind, 'loading');
  assert.equal(D.rolePerson(pending.duty,'outgoing').kind, 'loading');
  const empty = modelFromRecord(record());
  assert.equal(D.state(empty,'inspection').message, '北极星巡检正常');
  assert.equal(D.state(empty,'alerts').message, '告警大屏监控无告警信息');
});

test('morning maps the previous night across a year boundary and excludes changes', () => {
  const saved = record(), model = modelFromRecord(saved);
  assert.equal(shiftOf(saved), 'N');
  assert.equal(model.includeChanges, false);
  assert.deepEqual(model.errors, []);
  assert.equal(model.duty.outgoing.duty_date, '2026-12-31');
  assert.equal(model.duty.incoming.duty_date, '2027-01-01');
  assert.equal(D.handoverPeriod(model.duty,'N'), '2026年12月31日 21:00 至 2027年1月1日 09:00（晚班）');
  assert.match(D.roleLine(model.duty), /12月31日晚班 A 岗.*1月1日白班 A 岗/);
});

test('evening preserves grouped changes and uses two shifts on the same day', () => {
  const saved = record('evening');
  saved.snapshot.raw.changes = Object.fromEntries(D.groups.map(([key])=>[key,[]]));
  saved.snapshot.raw.changes.doingList = [{orderId:'CHANGE-1',beater:'提单人',executer:'执行人'}];
  const model = modelFromRecord(saved);
  assert.equal(shiftOf(saved), 'D');
  assert.equal(model.includeChanges, true);
  assert.equal(model.changes[0].group, '实施中');
  assert.equal(model.changes[0].beater, '提单人');
  assert.match(D.roleLine(model.duty), /1月1日白班 A 岗.*1月1日晚班 A 岗/);
});

test('saved personnel picks apply without mutating the snapshot or saved picks', () => {
  const saved = record();
  saved.picks.outgoing = D.memberKey(dispatch);
  saved.snapshot.raw.alerts = [{alertKey:'ALERT-1',status:'处理中'}];
  const before = structuredClone(saved), model = modelFromRecord(saved);
  assert.equal(D.rolePerson(model.duty,'outgoing').name, '李四');
  assert.equal(D.rolePerson(model.duty,'outgoing').picked, true);
  model.duty.picks.outgoing = 'changed';
  model.duty.outgoing.members[0].userName = 'changed';
  model.alerts[0].status = 'changed';
  assert.deepEqual(saved, before);
});

test('ambiguous personnel stay pending and an expired pick falls back to the provider default', () => {
  const saved = record();
  saved.snapshot.duty.outgoing.person = null;
  saved.snapshot.duty.outgoing.note = '存在多个候选，请选择';
  let person = D.rolePerson(modelFromRecord(saved).duty,'outgoing');
  assert.equal(person.kind, 'pending');
  assert.equal(person.name, '待指定');
  saved.picks.outgoing = D.memberKey(dispatch);
  person = D.rolePerson(modelFromRecord(saved).duty,'outgoing');
  assert.equal(person.name, '李四');
  assert.equal(person.picked, true);
  saved.snapshot.duty.outgoing.person = {...aPost};
  saved.picks.outgoing = 'member no longer on this shift';
  assert.equal(D.rolePerson(modelFromRecord(saved).duty,'outgoing').name, '张三');
});

test('morning duty cannot use the coming night as its outgoing shift', () => {
  const saved = record();
  saved.snapshot.duty.outgoing.duty_date = '2027-01-01';
  saved.picks.outgoing = D.memberKey(dispatch);
  const model = modelFromRecord(saved);
  assert.equal(model.duty.status, 'error');
  assert.equal(D.rolePerson(model.duty,'outgoing').kind, 'error');
  assert.equal(model.duty.picks, undefined);
});

test('a failed source remains unknown while other source data survives', () => {
  const saved = record();
  delete saved.snapshot.raw.alerts;
  saved.snapshot.raw.inspection = [{system:'订单系统',rule_name:'批次异常'}];
  const summary = imageSummary(saved);
  assert.equal(summary.alerts.kind, 'error');
  assert.equal(summary.alerts.count, null);
  assert.deepEqual(summary.alerts.statuses, []);
  assert.equal(summary.inspection.count, 1);
  assert.equal(summary.inspection.kind, 'bad');
});

test('image summary omits metadata and keeps source, role choice and brief todo descriptions', t => {
  plainTextParser(t);
  const saved = record();
  saved.picks.outgoing = D.memberKey(dispatch);
  saved.snapshot.raw.alerts = [{status:'已关闭'},{status:'已关闭'},{status:null}];
  saved.snapshot.raw.todos = [{jira_key:'TODO-1',assignee:'接口责任人',handover_content:'继续观察任务',remark:'原始内部备注'}];
  saved.manuals = [{title:'人工核对',owner:'补充责任人',source:'人工补充',note:'详细补充记录'}];
  const before = structuredClone(saved), summary = imageSummary(saved);
  assert.equal(summary.sourceLabel, '演示模式 · 演示样例');
  assert.equal(summary.scopeLine, '2027-01-01 · 早上交接');
  assert.equal(summary.metaLine, undefined);
  assert.equal(summary.roles[0].name, '李四');
  assert.equal(summary.changes, null);
  assert.deepEqual(summary.alerts.statuses, [{label:'已关闭',count:2},{label:'状态未提供',count:1}]);
  assert.equal(summary.todos.count, 2);
  assert.deepEqual(summary.todos.items.map(item=>item.owner), ['接口责任人','补充责任人']);
  assert.doesNotMatch(JSON.stringify(summary), /原始内部备注|详细补充记录/);
  assert.deepEqual(saved, before);
});

test('detail rows preserve manual provenance and upstream field meanings', t => {
  plainTextParser(t);
  const saved = record('evening');
  saved.snapshot.raw.todos = [{jira_key:'TODO-1',assignee:'经办甲',handover_by:'交接乙',handover_time:'09:00',project_id:'P-1',handover_alertNo:'ALERT-1',handover_content:'跟进任务',remark:'交接备注'}];
  const manual = {title:'人工补充',sys:'订单系统',owner:'值班甲',deadline:'',source:'人工补充',note:'人工备注'};
  const rows = itemRows(modelFromRecord(saved),[manual],'todos');
  assert.deepEqual(rows.map(row=>row.badges[0]), ['本班补充','接口待办']);
  assert.equal(rows[0].manual, manual);
  assert.equal(Object.fromEntries(rows[0].fields)['期限'], '未设置');
  assert.equal(Object.fromEntries(rows[1].fields)['经办人'], '经办甲');
  assert.equal(Object.fromEntries(rows[1].fields)['交接人'], '交接乙');
  assert.equal(rows[1].body, '跟进任务\n备注：交接备注');
});

test('timestamps display Shanghai time independently of the machine timezone', () => {
  assert.equal(timeText(null), '—');
  assert.match(timeText('2027-01-01T16:30:00Z'), /2027\/1\/2\s+00:30:00/);
});

function populatedRecord(size) {
  const saved = record('evening');
  saved.snapshot.raw.todos = Array.from({length:size}, (_, index) => ({jira_key:'TODO-'+index, assignee:'责任人-'+index, handover_content:'待办事项-'+index}));
  saved.snapshot.items = saved.snapshot.raw.todos.map((_, index) => ({key:'todos', id:'todo-'+index}));
  saved.snapshot.raw.alerts = Array.from({length:size}, (_, index) => ({status:index % 2 ? '处理中' : '已关闭'}));
  saved.snapshot.raw.inspection = Array.from({length:size}, () => ({system:'订单系统', rule_name:'核对异常'}));
  saved.snapshot.raw.changes = Object.fromEntries(D.groups.map(([key]) => [key, []]));
  saved.snapshot.raw.changes.doingList = Array.from({length:size}, (_, index) => ({orderId:'CHANGE-'+index}));
  return saved;
}

for (const size of [30, 300]) test(size+' todos produce at most five honest summaries and preserve every category total', t => {
  plainTextParser(t);
  const saved = populatedRecord(size), before = structuredClone(saved), brief = imageSummary(saved);
  for (const key of ['inspection','alerts','changes','todos']) assert.equal(brief[key].count, size);
  assert.equal(brief.todos.items.length, 5);
  assert.equal(brief.todos.selectionLabel, '前5条摘要');
  assert.equal(brief.todos.displayNote, '展示 5 / 共 '+size+'，完整待办见工作台');
  assert.deepEqual(brief.todos.items.map(item => item.id), ['todo-0','todo-1','todo-2','todo-3','todo-4']);
  assert.deepEqual(saved, before);
});

test('brief selects later-page and manual todos in the saved selection order', t => {
  plainTextParser(t);
  const saved = populatedRecord(30);
  saved.manuals = [{id:'added',title:'本班追加任务',owner:'人工负责人',source:'人工补充'}];
  saved.brief_item_ids = ['todo-29','manual-added','todo-20'];
  const brief = imageSummary(saved);
  assert.equal(brief.todos.count, 31);
  assert.equal(brief.todos.selectionLabel, '已选重点 3 条');
  assert.deepEqual(brief.todos.items.map(item => item.title), ['待办事项-29','本班追加任务','待办事项-20']);
  assert.equal(brief.todos.selectionWarning, '');
});

test('an empty upstream placeholder does not take a manual todo selection identity', t => {
  plainTextParser(t);
  const saved = record();
  saved.snapshot.items = [{key:'todos',id:'todos-empty'}];
  saved.manuals = [{id:'only',title:'仅人工补充',owner:'人工负责人'}];
  saved.brief_item_ids = ['manual-only'];
  const brief = imageSummary(saved);
  assert.equal(brief.todos.count, 1);
  assert.deepEqual(brief.todos.items.map(item => item.id), ['manual-only']);
  assert.equal(brief.todos.missingSelectionCount, 0);
});

test('stale selections stay visible as errors without silently substituting first-page todos', t => {
  plainTextParser(t);
  const saved = populatedRecord(30);
  saved.brief_item_ids = ['missing-id'];
  let brief = imageSummary(saved);
  assert.deepEqual(brief.todos.items, []);
  assert.equal(brief.todos.missingSelectionCount, 1);
  assert.match(brief.todos.selectionWarning, /已失效/);
  saved.brief_item_ids = ['todo-28','missing-id'];
  brief = imageSummary(saved);
  assert.deepEqual(brief.todos.items.map(item => item.id), ['todo-28']);
  assert.equal(brief.todos.missingSelectionCount, 1);
});

test('brief long text and oversized saved selections remain bounded without changing records', t => {
  plainTextParser(t);
  const saved = populatedRecord(30);
  saved.snapshot.raw.todos[0] = {jira_key:'任'.repeat(200),assignee:'责'.repeat(1000),handover_content:'文'.repeat(5000)};
  saved.brief_item_ids = Array.from({length:7}, (_, index) => 'todo-'+index);
  const before = structuredClone(saved), brief = imageSummary(saved);
  assert.equal(brief.todos.items.length, 5);
  assert.ok([...brief.todos.items[0].title].length <= 71);
  assert.ok([...brief.todos.items[0].owner].length <= 25);
  assert.ok([...brief.todos.items[0].label].length <= 25);
  assert.match(brief.todos.selectionWarning, /超过 5 条/);
  assert.deepEqual(saved, before);
});

test('unknown todo count remains distinct from empty and supports a selected manual item', t => {
  plainTextParser(t);
  const saved = record();
  assert.equal(imageSummary(saved).todos.count, 0);
  delete saved.snapshot.raw.todos;
  saved.manuals = [{id:'known',title:'已知补充',owner:'责任人'}];
  saved.brief_item_ids = ['manual-known'];
  const brief = imageSummary(saved);
  assert.equal(brief.todos.count, null);
  assert.equal(brief.todos.kind, 'error');
  assert.match(brief.todos.displayNote, /共 未知/);
  assert.deepEqual(brief.todos.items.map(item => item.id), ['manual-known']);
});

test('canvas layout keeps the same height for 30 and 300 todos and prints omission context', t => {
  plainTextParser(t);
  const previous = Object.getOwnPropertyDescriptor(globalThis, 'document'), canvases = [];
  Object.defineProperty(globalThis, 'document', {configurable:true,value:{createElement(tag) {
    assert.equal(tag, 'canvas');
    const lines = [], context = {
      measureText:value => ({width:[...value].length * 10}),
      fillRect() {}, beginPath() {}, roundRect() {}, fill() {}, fillText:value => lines.push(value),
    };
    const canvas = {getContext:() => context, toDataURL:() => 'data:image/png;stub', lines};
    canvases.push(canvas);
    return canvas;
  }}});
  t.after(() => {
    if (previous) Object.defineProperty(globalThis, 'document', previous);
    else delete globalThis.document;
  });
  renderImage(populatedRecord(30));
  renderImage(populatedRecord(300));
  assert.equal(canvases[0].height, canvases[1].height);
  for (const [index, size] of [30, 300].entries()) {
    assert.ok(canvases[index].lines.includes('展示 5 / 共 '+size+'，完整待办见工作台'));
    assert.ok(canvases[index].lines.some(line => line.includes('前5条摘要')));
    assert.ok(!canvases[index].lines.includes('待办事项-5'));
  }
});
