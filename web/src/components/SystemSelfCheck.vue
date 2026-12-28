<script setup>
import {ref} from 'vue';
import {request} from '../api.js';
import {timeText} from '../domain/handover.js';

const loading = ref(false);
const error = ref('');
const report = ref(null);

async function runCheck() {
  if (loading.value) return;
  loading.value = true;
  error.value = '';
  try {
    report.value = await request('/diagnostics/self-check', {method: 'POST', body: {}});
  } catch (err) {
    error.value = err.message || '自检执行失败';
  } finally {
    loading.value = false;
  }
}

function tone(status) {
  if (status === 'ok' || status === 'running') return 'success';
  if (status === 'error') return 'danger';
  return 'warning';
}

function labelOf(status) {
  return ({ok: '正常', running: '运行中', error: '异常', no_data: '无数据', unconfigured: '未接入', stale: '心跳超时', stopped: '未启动'})[status] || status;
}
</script>

<template>
  <section class="panel self-check-panel" aria-labelledby="self-check-title">
    <header class="section-heading">
      <div>
        <h2 id="self-check-title">系统与数据源一键自检</h2>
        <p class="muted">只读探测 SQLite 完整性、后台守护线程、SSO TGC 缓存、AI/推送配置及全部 10 路采集数据源（绝不触发外部写操作或消息发送）</p>
      </div>
      <button type="button" class="button primary small" :disabled="loading" @click="runCheck">
        {{ loading ? '正在自检…' : '立即执行只读自检' }}
      </button>
    </header>

    <p v-if="error" class="error-message" role="alert">{{ error }}</p>

    <template v-if="report">
      <div class="diag-grid">
        <div class="diag-box">
          <span class="diag-label">SQLite 数据库</span>
          <strong>
            <span class="status-chip" :class="tone(report.database.status)">{{ labelOf(report.database.status) }}</span>
            Schema V{{ report.database.schema_version }}
          </strong>
          <small>WAL 模式：{{ report.database.journal_mode }} · {{ report.database.size_kb }} KB · {{ report.database.elapsed_ms }} ms</small>
        </div>
        <div class="diag-box">
          <span class="diag-label">后台守护进程</span>
          <strong>
            提醒 <span class="status-chip" :class="tone(report.workers.reminder.status)">{{ labelOf(report.workers.reminder.status) }}</span>
            采集 <span class="status-chip" :class="tone(report.workers.collection.status)">{{ labelOf(report.workers.collection.status) }}</span>
          </strong>
          <small>自检时间：{{ timeText(report.checked_at) }}</small>
        </div>
        <div class="diag-box">
          <span class="diag-label">SSO 单飞 TGC 缓存</span>
          <strong>命中 {{ report.sso_tgc_cache.hits }} / 刷新 {{ report.sso_tgc_cache.refreshes }}</strong>
          <small>当前有效令牌：{{ report.sso_tgc_cache.cached_entries }} 个 · 失效淘汰 {{ report.sso_tgc_cache.invalidations }} 次</small>
        </div>
        <div class="diag-box">
          <span class="diag-label">AI 助手 & 推送网关</span>
          <strong>
            AI {{ report.ai_assistant.configured ? '已配置' : '未配置' }} · 推送 {{ report.push.mode }}
          </strong>
          <small>默认群：{{ report.push.group_id || '未设置' }} · 强回执校验：{{ report.push.verifier_configured ? '已启用' : '默认规则' }}</small>
        </div>
      </div>

      <div class="table-wrap">
        <table>
          <thead>
            <tr><th>数据源</th><th>标识</th><th>探测状态</th><th>耗时</th><th>详情</th></tr>
          </thead>
          <tbody>
            <tr v-for="row in report.adapters" :key="row.key">
              <td><strong>{{ row.label }}</strong></td>
              <td><code>{{ row.key }}</code></td>
              <td><span class="status-chip" :class="tone(row.status)">{{ labelOf(row.status) }}</span></td>
              <td class="num">{{ row.elapsed_ms }} ms</td>
              <td>{{ row.detail }}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </template>
  </section>
</template>

<style scoped>
.self-check-panel { display: grid; gap: 12px; }
.self-check-panel h2 { margin: 0; font-size: 16px; color: #223956; }
.self-check-panel p { margin: 4px 0 0; font-size: 12px; }
.diag-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 10px; }
.diag-box { border: 1px solid #dce5f0; border-radius: 8px; padding: 10px 12px; background: #f9fbfe; display: grid; gap: 4px; }
.diag-label { font-size: 11px; color: #677b95; }
.diag-box strong { font-size: 13px; color: #223b59; display: flex; align-items: center; flex-wrap: wrap; gap: 6px; }
.diag-box small { font-size: 11px; color: #6c7f99; }
.num { font-variant-numeric: tabular-nums; white-space: nowrap; }
@media (max-width: 720px) { .diag-grid { grid-template-columns: 1fr; } }
</style>
