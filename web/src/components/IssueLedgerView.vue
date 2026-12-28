<script setup>
import {computed, nextTick, onMounted, reactive, ref} from 'vue';
import {request} from '../api.js';
import AppModal from './AppModal.vue';
import {timeText} from '../domain/handover.js';

const emit = defineEmits(['changed']);
const loading = ref(false), saving = ref(false), error = ref(''), info = ref('');
const data = ref({items: [], total: 0, page: 1, page_size: 20, stats: {}, facets: {}});
const filters = reactive({
  issue_no: '', status: 'open', governance_status: '', reason_type: '',
  system_code: '', urgency: '', reporter: '', assignee: '', q: '',
  date_from: '', date_to: '', handover_only: false, wiki_rejected_only: false,
  page: 1, page_size: 20,
});

const editorOpen = ref(false), editingId = ref(null), editorEl = ref(null);
const form = reactive({
  status: 'open', reason_type: '值班待办', show_in_handover: true,
  governance_status: '1_未分拣', urgency: '中', system_code: '',
  title: '', content_html: '', reporter: '值班员', assignee: '',
  alert_no: '', jira_key: '', jira_status: '', wiki_url: '', wiki_rejected: false, remark: '', expected_version: null,
});

const detailIssue = ref(null), logModalIssue = ref(null), logKind = ref('worklog'), logContent = ref(''), logAuthor = ref('值班员');
const jiraModalIssue = ref(null), jiraKeyInput = ref(''), jiraStatusInput = ref('待办');

const pageCount = computed(() => Math.max(1, Math.ceil((data.value.total || 0) / filters.page_size)));

async function load() {
  loading.value = true; error.value = '';
  try {
    const params = new URLSearchParams();
    for (const [k, v] of Object.entries(filters)) {
      if (v !== '' && v !== false && v !== null) params.set(k, String(v));
    }
    data.value = await request('/issues?' + params);
  } catch (err) {
    error.value = err.message;
  } finally { loading.value = false; }
}

function resetFilters() {
  Object.assign(filters, {
    issue_no: '', status: 'open', governance_status: '', reason_type: '',
    system_code: '', urgency: '', reporter: '', assignee: '', q: '',
    date_from: '', date_to: '', handover_only: false, wiki_rejected_only: false, page: 1,
  });
  load();
}

function openCreate(presetReason = '值班待办') {
  editingId.value = null;
  Object.assign(form, {
    status: 'open', reason_type: presetReason, show_in_handover: presetReason === '值班待办',
    governance_status: '1_未分拣', urgency: '中', system_code: '',
    title: '', content_html: '', reporter: '值班员', assignee: '',
    alert_no: '', jira_key: '', jira_status: '', wiki_url: '', wiki_rejected: false, remark: '', expected_version: null,
  });
  editorOpen.value = true;
  nextTick(() => { if (editorEl.value) editorEl.value.innerHTML = ''; });
}

async function openEdit(row) {
  editingId.value = row.id;
  Object.assign(form, {
    status: row.status, reason_type: row.reason_type, show_in_handover: Boolean(row.show_in_handover),
    governance_status: row.governance_status, urgency: row.urgency, system_code: row.system_code,
    title: row.title, content_html: row.content_html || '', reporter: row.reporter, assignee: row.assignee,
    alert_no: row.alert_no || '', jira_key: row.jira_key || '', jira_status: row.jira_status || '',
    wiki_url: row.wiki_url || '', wiki_rejected: Boolean(row.wiki_rejected), remark: row.remark || '',
    expected_version: row.version,
  });
  editorOpen.value = true;
  nextTick(() => { if (editorEl.value) editorEl.value.innerHTML = form.content_html; });
}

function onReasonChange() {
  if (!editingId.value) form.show_in_handover = form.reason_type === '值班待办';
}

function execFormat(cmd, value = null) {
  editorEl.value?.focus();
  document.execCommand(cmd, false, value);
  syncEditorHtml();
}

function syncEditorHtml() {
  form.content_html = editorEl.value ? editorEl.value.innerHTML : '';
}

async function uploadImageFile(file) {
  const reader = new FileReader();
  const dataUrl = await new Promise((resolve, reject) => {
    reader.onload = () => resolve(reader.result);
    reader.onerror = reject;
    reader.readAsDataURL(file);
  });
  const uploaded = await request('/issues/attachments', {
    method: 'POST', body: {filename: file.name || 'screenshot.png', data_url: dataUrl},
  });
  editorEl.value?.focus();
  document.execCommand('insertHTML', false, `<p><img src="${uploaded.url}" alt="${uploaded.filename}" style="max-width:100%"></p>`);
  syncEditorHtml();
}

async function onEditorPaste(event) {
  const items = event.clipboardData?.items || [];
  for (const item of items) {
    if (item.type?.startsWith('image/')) {
      event.preventDefault();
      const file = item.getAsFile();
      if (file) {
        try { await uploadImageFile(file); } catch (err) { error.value = err.message; }
      }
      return;
    }
  }
}

async function onFilePick(event) {
  const file = event.target.files?.[0];
  event.target.value = '';
  if (!file) return;
  try { await uploadImageFile(file); } catch (err) { error.value = err.message; }
}

async function saveIssue() {
  syncEditorHtml();
  saving.value = true; error.value = ''; info.value = '';
  try {
    const payload = {...form};
    if (editingId.value) {
      await request('/issues/' + encodeURIComponent(editingId.value), {method: 'PATCH', body: payload});
      info.value = '交接事项已更新。';
    } else {
      delete payload.expected_version;
      await request('/issues', {method: 'POST', body: payload});
      info.value = '已登记新交接事项' + (form.show_in_handover ? '（将自动显示于值班交接待办）' : '') + '。';
    }
    editorOpen.value = false;
    await load();
    emit('changed');
  } catch (err) {
    error.value = err.message;
  } finally { saving.value = false; }
}

async function toggleStatus(row) {
  saving.value = true; error.value = '';
  try {
    await request('/issues/' + encodeURIComponent(row.id), {
      method: 'PATCH',
      body: {status: row.status === 'open' ? 'closed' : 'open', expected_version: row.version},
    });
    await load();
    emit('changed');
  } catch (err) { error.value = err.message; }
  finally { saving.value = false; }
}

async function toggleHandoverDisplay(row) {
  saving.value = true; error.value = '';
  try {
    await request('/issues/' + encodeURIComponent(row.id), {
      method: 'PATCH',
      body: {show_in_handover: !row.show_in_handover, expected_version: row.version},
    });
    await load();
    emit('changed');
  } catch (err) { error.value = err.message; }
  finally { saving.value = false; }
}

async function removeIssue(row) {
  if (!window.confirm(`确认删除事项 #${row.issue_no}（${row.title}）？`)) return;
  saving.value = true; error.value = '';
  try {
    await request('/issues/' + encodeURIComponent(row.id), {method: 'DELETE'});
    info.value = '事项已删除。';
    await load();
    emit('changed');
  } catch (err) { error.value = err.message; }
  finally { saving.value = false; }
}

async function openDetail(row) {
  try { detailIssue.value = await request('/issues/' + encodeURIComponent(row.id)); }
  catch (err) { error.value = err.message; }
}

async function openLogs(row, kind = 'worklog') {
  logKind.value = kind;
  logContent.value = '';
  try { logModalIssue.value = await request('/issues/' + encodeURIComponent(row.id)); }
  catch (err) { error.value = err.message; }
}

async function submitLog() {
  if (!logModalIssue.value || !logContent.value.trim()) return;
  saving.value = true; error.value = '';
  try {
    logModalIssue.value = await request('/issues/' + encodeURIComponent(logModalIssue.value.id) + '/logs', {
      method: 'POST', body: {kind: logKind.value, author: logAuthor.value || '值班员', content: logContent.value.trim()},
    });
    logContent.value = '';
    await load();
  } catch (err) { error.value = err.message; }
  finally { saving.value = false; }
}

function openJira(row) {
  jiraModalIssue.value = row;
  jiraKeyInput.value = row.jira_key || '';
  jiraStatusInput.value = row.jira_status || '待办';
}

async function submitJira() {
  if (!jiraModalIssue.value) return;
  saving.value = true; error.value = '';
  try {
    await request('/issues/' + encodeURIComponent(jiraModalIssue.value.id) + '/convert-jira', {
      method: 'POST', body: {jira_key: jiraKeyInput.value.trim(), jira_status: jiraStatusInput.value.trim() || '待办'},
    });
    jiraModalIssue.value = null;
    info.value = '已关联/转入 JIRA 单号。';
    await load();
  } catch (err) { error.value = err.message; }
  finally { saving.value = false; }
}

onMounted(load);
</script>

<template>
  <section class="panel ledger-view" aria-labelledby="ledger-title">
    <header class="ledger-header">
      <div>
        <h2 id="ledger-title">交接事项登记</h2>
        <p class="muted">未关闭的值班待办默认纳入交接。可在「进交接」列单独调整。</p>
      </div>
      <div class="ledger-top-actions">
        <button type="button" class="button primary" :disabled="saving" @click="openCreate('值班待办')">＋ 新增交接事项</button>
        <button type="button" class="button ghost" :disabled="loading" @click="load">刷新台账</button>
      </div>
    </header>

    <div class="ledger-kpi-strip">
      <button type="button" class="kpi-pill" :class="{active:!filters.handover_only && !filters.wiki_rejected_only && filters.status==='open'}" @click="filters.status='open';filters.handover_only=false;filters.wiki_rejected_only=false;filters.page=1;load()">
        <span>跟进中</span><strong>{{ data.stats?.open_count ?? 0 }}</strong>
      </button>
      <button type="button" class="kpi-pill highlight" :class="{active:filters.handover_only}" @click="filters.handover_only=!filters.handover_only;filters.wiki_rejected_only=false;filters.status='open';filters.page=1;load()">
        <span>纳入值班交接</span><strong>{{ data.stats?.handover_open_count ?? 0 }}</strong>
      </button>
      <button type="button" class="kpi-pill danger" :class="{active:filters.wiki_rejected_only}" @click="filters.wiki_rejected_only=!filters.wiki_rejected_only;filters.handover_only=false;filters.page=1;load()">
        <span>知识库驳回待完善</span><strong>{{ data.stats?.wiki_rejected_count ?? 0 }}</strong>
      </button>
      <div class="kpi-pill muted-pill"><span>台账累计</span><strong>{{ data.stats?.total ?? 0 }}</strong></div>
    </div>

    <p v-if="data.stats?.wiki_rejected_count" class="wiki-reject-banner" role="status">
      红色背景代表知识库审批驳回的文档，请及时处理并完善知识库！
    </p>
    <p v-if="error" class="error-message" role="alert">{{ error }}</p>
    <p v-else-if="info" class="success-message" role="status">{{ info }}</p>

    <form class="ledger-filters" @submit.prevent="filters.page=1;load()">
      <label>事项 ID<input v-model="filters.issue_no" placeholder="如 20250"></label>
      <label>事项状态<select v-model="filters.status"><option value="">全部状态</option><option value="open">正常（跟进中）</option><option value="closed">已关闭</option></select></label>
      <label>交接原因<select v-model="filters.reason_type"><option value="">全部原因</option><option v-for="t in data.facets?.reason_types || ['原因排查','值班待办','自动切换','故障告警','变更反馈']" :key="t" :value="t">{{ t }}</option></select></label>
      <label>治理状态<select v-model="filters.governance_status"><option value="">全部治理状态</option><option v-for="g in data.facets?.governance_statuses || ['1_未分拣','2_分析中','3_治理中','4_待验收','5_已闭环']" :key="g" :value="g">{{ g }}</option></select></label>
      <label>S项目<select v-model="filters.system_code"><option value="">全部项目</option><option v-for="s in data.facets?.systems || []" :key="s" :value="s">{{ s }}</option></select></label>
      <label>紧急程度<select v-model="filters.urgency"><option value="">全部</option><option v-for="u in ['紧急','高','中','低']" :key="u" :value="u">{{ u }}</option></select></label>
      <label>登记内容<input v-model="filters.q" placeholder="搜索标题、正文、JIRA或告警号"></label>
      <label>经办人<input v-model="filters.assignee" placeholder="姓名/账号"></label>
      <div class="filter-buttons">
        <button type="submit" class="button primary small" :disabled="loading">搜索</button>
        <button type="button" class="button ghost small" :disabled="loading" @click="resetFilters">重置</button>
      </div>
    </form>

    <div class="table-wrap ledger-table-wrap">
      <table class="ledger-table">
        <thead>
          <tr>
            <th style="width:74px">编号</th>
            <th style="width:74px">状态</th>
            <th style="width:88px">进交接</th>
            <th style="min-width:240px">事项描述</th>
            <th style="width:86px">S项目</th>
            <th style="width:92px">交接原因</th>
            <th style="width:70px">紧急度</th>
            <th style="width:82px">经办人</th>
            <th style="width:128px">最近 JIRA 状态</th>
            <th style="width:94px">治理状态</th>
            <th style="width:100px">登记时间</th>
            <th style="width:210px">操作</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="row in data.items" :key="row.id" :class="{'wiki-rejected-row':row.wiki_rejected && row.status==='open','closed-row':row.status==='closed'}">
            <td><code>{{ row.issue_no }}</code></td>
            <td>
              <button type="button" class="switch-toggle" :class="{on:row.status==='open'}" :title="row.status==='open'?'正常（点击关闭）':'已关闭（点击重新开启）'" :disabled="saving" @click="toggleStatus(row)">
                <span class="knob"></span>
              </button>
            </td>
            <td>
              <button type="button" class="handover-pill-btn" :class="{active:row.show_in_handover}" :disabled="saving" @click="toggleHandoverDisplay(row)">
                {{ row.show_in_handover ? '✓ 进交接' : '仅台账' }}
              </button>
            </td>
            <td>
              <div class="issue-title-cell">
                <strong>{{ row.title }}</strong>
                <div class="issue-submeta">
                  <span>登记人：{{ row.reporter }}</span>
                  <span v-if="row.alert_no">告警：{{ row.alert_no }}</span>
                  <span v-if="row.wiki_rejected" class="badge bad">知识库已驳回</span>
                </div>
              </div>
            </td>
            <td><span class="sys-tag">{{ row.system_code }}</span></td>
            <td><span class="reason-tag" :class="{duty:row.reason_type==='值班待办'}">{{ row.reason_type }}</span></td>
            <td><span class="urgency-tag" :class="'u-'+row.urgency">{{ row.urgency }}</span></td>
            <td>{{ row.assignee }}</td>
            <td>
              <span v-if="row.jira_key" class="jira-badge">{{ row.jira_key }}<small v-if="row.jira_status"> : {{ row.jira_status }}</small></span>
              <span v-else class="muted">—</span>
            </td>
            <td><span class="gov-tag">{{ row.governance_status }}</span></td>
            <td><small>{{ (row.created_at || '').slice(0,10) }}</small></td>
            <td class="row-ops">
              <button type="button" class="text-button" @click="openDetail(row)">详情</button>
              <button type="button" class="text-button" @click="openEdit(row)">修改</button>
              <button type="button" class="text-button" @click="openLogs(row,'worklog')">日志({{ row.log_count }})</button>
              <button type="button" class="text-button" @click="openLogs(row,'remark')">备注</button>
              <button type="button" class="text-button" @click="openJira(row)">转JIRA</button>
              <a v-if="row.wiki_url" :href="row.wiki_url" target="_blank" rel="noopener noreferrer" class="text-button">知识库</a>
              <button type="button" class="text-button danger-text" @click="removeIssue(row)">删除</button>
            </td>
          </tr>
        </tbody>
      </table>
      <p v-if="!data.items?.length" class="empty-state">{{ loading ? '正在加载交接事项…' : '暂无符合条件的交接事项。' }}</p>
    </div>

    <div v-if="data.total > filters.page_size" class="ledger-pager">
      <span>共 {{ data.total }} 条 · 第 {{ filters.page }} / {{ pageCount }} 页</span>
      <button type="button" class="button ghost small" :disabled="filters.page<=1" @click="filters.page--;load()">上一页</button>
      <button type="button" class="button ghost small" :disabled="filters.page>=pageCount" @click="filters.page++;load()">下一页</button>
    </div>
  </section>

  <!-- Add / Edit Modal (faithful to input/1.jpg + rich text & screenshot paste) -->
  <AppModal v-if="editorOpen" :title="editingId ? '编辑日常交接事项' : '添加日常交接事项'" wide :close-disabled="saving" @close="editorOpen=false">
    <form class="issue-form" @submit.prevent="saveIssue">
      <div class="form-row-inline">
        <label>事项状态
          <select v-model="form.status"><option value="open">正常（跟进中）</option><option value="closed">已关闭</option></select>
        </label>
        <label>交接标题（选填，留空自动取首行）<input v-model="form.title" maxlength="200" placeholder="一句话概括交接事项"></label>
      </div>

      <div class="rich-editor-block">
        <div class="rich-toolbar">
          <span class="toolbar-label">事项描述（支持直接 Ctrl+V 粘贴截图）</span>
          <button type="button" @click="execFormat('bold')"><b>B</b></button>
          <button type="button" @click="execFormat('italic')"><i>I</i></button>
          <button type="button" @click="execFormat('underline')"><u>U</u></button>
          <button type="button" @click="execFormat('insertUnorderedList')">• 列表</button>
          <button type="button" @click="execFormat('insertOrderedList')">1. 列表</button>
          <label class="upload-img-btn">插入图片<input type="file" accept="image/*" hidden @change="onFilePick"></label>
        </div>
        <div ref="editorEl" class="rich-editor-area" contenteditable="true" @input="syncEditorHtml" @paste="onEditorPaste" data-placeholder="请输入详细交接事项内容，可直接粘贴故障日志或截图…"></div>
      </div>

      <div class="form-grid four-cols">
        <label><span>* 交接原因</span>
          <select v-model="form.reason_type" required @change="onReasonChange">
            <option value="原因排查">原因排查</option>
            <option value="值班待办">值班待办（默认进值班交接）</option>
            <option value="自动切换">自动切换</option>
            <option value="故障告警">故障告警</option>
            <option value="变更反馈">变更反馈</option>
          </select>
        </label>
        <label><span>* 经办人</span><input v-model="form.assignee" required placeholder="输入经办人姓名/账号"></label>
        <label><span>* S项目 / 系统</span><input v-model="form.system_code" required placeholder="如 PAY / ORDER / DASP"></label>
        <label><span>* 紧急程度</span>
          <select v-model="form.urgency" required>
            <option value="紧急">紧急</option><option value="高">高</option><option value="中">中</option><option value="低">低</option>
          </select>
        </label>
      </div>

      <div class="form-grid three-cols">
        <label>告警编号<input v-model="form.alert_no" placeholder="选填，关联告警单号"></label>
        <label>治理状态
          <select v-model="form.governance_status">
            <option value="1_未分拣">1_未分拣</option><option value="2_分析中">2_分析中</option>
            <option value="3_治理中">3_治理中</option><option value="4_待验收">4_待验收</option><option value="5_已闭环">5_已闭环</option>
          </select>
        </label>
        <label>登记人<input v-model="form.reporter" placeholder="登记人姓名"></label>
      </div>

      <div class="form-grid two-cols">
        <label>备注<input v-model="form.remark" placeholder="请输入补充备注"></label>
        <label>知识库链接<input v-model="form.wiki_url" placeholder="https://.../pages/viewpage.action?pageId=（非必填）"></label>
      </div>

      <div class="form-checkboxes">
        <label class="checkbox-line"><input v-model="form.show_in_handover" type="checkbox"> <strong>纳入值班交接工作台显示</strong>（默认「值班待办」类自动开启，其他分类按需勾选）</label>
        <label class="checkbox-line"><input v-model="form.wiki_rejected" type="checkbox"> 标记为「知识库审批驳回」（列表红底高亮提醒完善文档）</label>
      </div>

      <div class="form-actions">
        <button type="button" class="button ghost" :disabled="saving" @click="editorOpen=false">取消</button>
        <button type="submit" class="button primary" :disabled="saving">{{ saving ? '保存中…' : '确定保存' }}</button>
      </div>
    </form>
  </AppModal>

  <!-- Detail Modal -->
  <AppModal v-if="detailIssue" :title="`事项详情 #${detailIssue.issue_no} · ${detailIssue.title}`" wide @close="detailIssue=null">
    <div class="detail-meta-grid">
      <div><span>交接原因：</span><strong>{{ detailIssue.reason_type }}</strong></div>
      <div><span>纳入交接：</span><strong>{{ detailIssue.show_in_handover ? '是（值班交接可见）' : '否（仅台账）' }}</strong></div>
      <div><span>S项目：</span><strong>{{ detailIssue.system_code }}</strong></div>
      <div><span>紧急程度：</span><strong>{{ detailIssue.urgency }}</strong></div>
      <div><span>登记人 / 经办人：</span><strong>{{ detailIssue.reporter }} → {{ detailIssue.assignee }}</strong></div>
      <div><span>治理状态：</span><strong>{{ detailIssue.governance_status }}</strong></div>
      <div v-if="detailIssue.jira_key"><span>关联 JIRA：</span><strong>{{ detailIssue.jira_key }}（{{ detailIssue.jira_status || '—' }}）</strong></div>
      <div v-if="detailIssue.alert_no"><span>告警编号：</span><strong>{{ detailIssue.alert_no }}</strong></div>
      <div v-if="detailIssue.wiki_url"><span>知识库：</span><a :href="detailIssue.wiki_url" target="_blank" rel="noopener noreferrer">打开文档 ↗</a></div>
    </div>
    <div class="rich-preview" v-html="detailIssue.content_html || '<p class=muted>无富文本正文</p>'"></div>
    <p v-if="detailIssue.remark" class="detail-remark"><strong>备注：</strong>{{ detailIssue.remark }}</p>
    <div v-if="detailIssue.logs?.length" class="log-timeline">
      <h4>工作日志与流转记录</h4>
      <ul>
        <li v-for="log in detailIssue.logs" :key="log.id">
          <span class="log-badge">{{ log.kind==='remark'?'备注':log.kind==='jira'?'JIRA':log.kind==='status'?'状态':'工作日志' }}</span>
          <strong>{{ log.author }}</strong> <small>{{ timeText(log.created_at) }}</small>
          <p>{{ log.content }}</p>
        </li>
      </ul>
    </div>
  </AppModal>

  <!-- Worklog / Remark Modal -->
  <AppModal v-if="logModalIssue" :title="`#${logModalIssue.issue_no} · ${logKind==='remark'?'更新备注':'工作日志'}`" @close="logModalIssue=null">
    <form class="log-form" @submit.prevent="submitLog">
      <div class="form-grid two-cols">
        <label>记录类型<select v-model="logKind"><option value="worklog">工作日志</option><option value="remark">备注（同步更新列表备注）</option></select></label>
        <label>填写人<input v-model="logAuthor" required></label>
      </div>
      <label>内容<textarea v-model="logContent" rows="3" required placeholder="输入排查进展、处置动作或跟进备注…"></textarea></label>
      <div class="form-actions"><button type="submit" class="button primary small" :disabled="saving || !logContent.trim()">保存记录</button></div>
    </form>
    <div v-if="logModalIssue.logs?.length" class="log-timeline">
      <ul>
        <li v-for="log in logModalIssue.logs" :key="log.id">
          <span class="log-badge">{{ log.kind }}</span> <strong>{{ log.author }}</strong> <small>{{ timeText(log.created_at) }}</small>
          <p>{{ log.content }}</p>
        </li>
      </ul>
    </div>
  </AppModal>

  <!-- Convert / Link JIRA Modal -->
  <AppModal v-if="jiraModalIssue" :title="`关联 / 转 JIRA · #${jiraModalIssue.issue_no}`" @close="jiraModalIssue=null">
    <form @submit.prevent="submitJira">
      <div class="form-grid two-cols">
        <label>JIRA 单号（演示模式留空可自动生成）<input v-model="jiraKeyInput" placeholder="如 PAY-17352"></label>
        <label>JIRA 状态<select v-model="jiraStatusInput"><option>待办</option><option>处理中</option><option>待验证</option><option>已完成</option></select></label>
      </div>
      <div class="form-actions">
        <button type="button" class="button ghost" @click="jiraModalIssue=null">取消</button>
        <button type="submit" class="button primary" :disabled="saving">确认关联</button>
      </div>
    </form>
  </AppModal>
</template>

<style scoped>
.ledger-header{display:flex;justify-content:space-between;align-items:flex-start;gap:14px;flex-wrap:wrap;margin-bottom:14px}
.ledger-header h2{margin:0;font-size:18px;color:#1d3557}.ledger-header p{margin:5px 0 0;font-size:12px}
.ledger-top-actions{display:flex;gap:8px;flex-wrap:wrap}
.ledger-kpi-strip{display:flex;gap:10px;flex-wrap:wrap;margin-bottom:12px}
.kpi-pill{display:flex;align-items:center;gap:10px;padding:8px 14px;border:1px solid #d7e2f0;border-radius:8px;background:#f7fafe;color:#3d5879;font-size:12px;cursor:pointer}
.kpi-pill strong{font-size:18px;font-variant-numeric:tabular-nums;color:#1d3e6f}
.kpi-pill.highlight{background:#edf5ff;border-color:#b5d0f6}.kpi-pill.highlight strong{color:#2357b3}
.kpi-pill.danger{background:#fff5f5;border-color:#f0c6cc;color:#9f2d3e}.kpi-pill.danger strong{color:#c02d42}
.kpi-pill.active{outline:2px solid #3265d7;outline-offset:1px}
.muted-pill{cursor:default;background:#f8fafc}
.wiki-reject-banner{margin:0 0 12px;padding:8px 12px;border:1px solid #f2c3cb;border-radius:7px;background:#fff1f3;color:#9f293c;font-size:12px;font-weight:500}
.ledger-filters{display:grid;grid-template-columns:repeat(auto-fill,minmax(160px,1fr));gap:10px;padding:12px;border:1px solid #e1e8f2;border-radius:8px;background:#f9fbfd;margin-bottom:14px}
.ledger-filters label{display:flex;flex-direction:column;gap:4px;font-size:11px;color:#5f728c}
.ledger-filters input,.ledger-filters select{padding:6px 8px;border:1px solid #cdd8e7;border-radius:6px;font-size:12px;background:#fff}
.filter-buttons{display:flex;align-items:flex-end;gap:8px}
.ledger-table{width:100%;border-collapse:collapse;font-size:12px}
.ledger-table th,.ledger-table td{padding:9px 8px;border-bottom:1px solid #e4ebf4;text-align:left;vertical-align:middle}
.ledger-table th{background:#f2f6fb;color:#586d87;font-weight:600;white-space:nowrap}
.ledger-table tr.wiki-rejected-row{background:#fff2f4}
.ledger-table tr.closed-row{opacity:.65}
.switch-toggle{position:relative;width:36px;height:20px;border-radius:11px;border:0;background:#c5d1df;cursor:pointer;padding:0;transition:background .15s}
.switch-toggle.on{background:#2d71e6}
.switch-toggle .knob{position:absolute;top:2px;left:2px;width:16px;height:16px;border-radius:50%;background:#fff;transition:transform .15s}
.switch-toggle.on .knob{transform:translateX(16px)}
.handover-pill-btn{padding:2px 7px;border-radius:5px;border:1px solid #d5dfec;background:#f5f8fc;color:#6b7e96;font-size:11px;cursor:pointer;white-space:nowrap}
.handover-pill-btn.active{border-color:#9dd2b5;background:#ebf8f0;color:#1d6f49;font-weight:600}
.issue-title-cell strong{display:block;color:#203959;font-size:12.5px;line-height:1.45}
.issue-submeta{display:flex;gap:8px;flex-wrap:wrap;margin-top:3px;font-size:11px;color:#788ba3}
.sys-tag{display:inline-block;padding:1px 6px;border-radius:4px;background:#eaf1fb;color:#2b5797;font-weight:600;font-size:11px}
.reason-tag{display:inline-block;padding:2px 6px;border-radius:4px;background:#eef2f7;color:#51657e;font-size:11px;white-space:nowrap}
.reason-tag.duty{background:#e7f2ff;color:#1f58b8;font-weight:600}
.urgency-tag{display:inline-block;padding:1px 6px;border-radius:4px;font-size:11px;font-weight:600}
.urgency-tag.u-紧急{background:#ffe9ec;color:#b8283e}.urgency-tag.u-高{background:#fff3df;color:#9c5d11}.urgency-tag.u-中{background:#edf4fc;color:#35639c}.urgency-tag.u-低{background:#f1f4f8;color:#6c7d92}
.jira-badge{color:#265db5;font-weight:500;white-space:nowrap}.jira-badge small{color:#6a7c94;font-weight:400}
.gov-tag{padding:1px 6px;border-radius:4px;background:#f3f5f8;color:#556881;font-size:11px;white-space:nowrap}
.row-ops{white-space:nowrap}.row-ops .text-button{margin-right:6px;font-size:11.5px}.danger-text{color:#b63448}
.ledger-pager{display:flex;align-items:center;justify-content:flex-end;gap:10px;margin-top:12px;font-size:12px;color:#5f728c}
.issue-form{display:grid;gap:12px}
.form-row-inline{display:grid;grid-template-columns:180px 1fr;gap:12px}
.form-grid.four-cols{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:10px}
.form-grid.three-cols{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:10px}
.form-grid.two-cols{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:10px}
.issue-form label{display:flex;flex-direction:column;gap:4px;font-size:12px;color:#4a607a}
.issue-form input,.issue-form select,.issue-form textarea{padding:7px 9px;border:1px solid #cbd7e6;border-radius:6px;font-size:12.5px}
.rich-editor-block{border:1px solid #cbd7e6;border-radius:8px;overflow:hidden;background:#fff}
.rich-toolbar{display:flex;align-items:center;gap:6px;padding:6px 10px;background:#f3f6fb;border-bottom:1px solid #e0e7f1;flex-wrap:wrap}
.toolbar-label{font-size:11px;color:#687c96;margin-right:auto}
.rich-toolbar button,.upload-img-btn{padding:3px 8px;border:1px solid #d1dce9;border-radius:5px;background:#fff;color:#334d6e;font-size:12px;cursor:pointer}
.rich-editor-area{min-height:130px;max-height:300px;overflow:auto;padding:10px 12px;font-size:13px;line-height:1.65;outline:none}
.rich-editor-area:empty::before{content:attr(data-placeholder);color:#97a5b8}
.form-checkboxes{display:flex;gap:18px;flex-wrap:wrap;padding:8px 10px;background:#f7fafe;border-radius:6px;border:1px solid #e1eaf5}
.checkbox-line{flex-direction:row!important;align-items:center;gap:6px!important;cursor:pointer}
.detail-meta-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(220px,1fr));gap:8px 14px;padding:10px 12px;background:#f6f9fd;border-radius:8px;font-size:12px;margin-bottom:12px}
.detail-meta-grid span{color:#74869e}
.rich-preview{padding:12px;border:1px solid #e2eaf3;border-radius:8px;background:#fff;font-size:13px;line-height:1.7;margin-bottom:12px}
.rich-preview :deep(img){max-width:100%;border-radius:6px;border:1px solid #dce4ef}
.detail-remark{padding:8px 10px;background:#fffaf0;border-left:3px solid #e0b467;font-size:12px;margin:0 0 12px}
.log-timeline ul{list-style:none;padding:0;margin:8px 0 0;display:grid;gap:8px}
.log-timeline li{padding:8px 10px;border:1px solid #e4ebf4;border-radius:7px;background:#fafcff;font-size:12px}
.log-timeline li p{margin:4px 0 0;color:#3e5573;white-space:pre-wrap}
.log-badge{display:inline-block;padding:1px 5px;border-radius:4px;background:#e8f0fc;color:#2c5ba8;font-size:10px;margin-right:6px}
@media(max-width:900px){.form-grid.four-cols,.form-grid.three-cols,.form-row-inline{grid-template-columns:1fr}}
</style>
