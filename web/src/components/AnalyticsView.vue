<script setup>
import {computed, onMounted, ref, watch} from 'vue';
import {request} from '../api.js';
import {timeText} from '../domain/handover.js';

const days = ref(30);
const loading = ref(false);
const exporting = ref(false);
const error = ref('');
const data = ref(null);

async function load() {
  loading.value = true;
  error.value = '';
  try {
    data.value = await request('/analytics/summary?days=' + days.value);
  } catch (err) {
    error.value = err.message || '运维看板加载失败';
  } finally {
    loading.value = false;
  }
}

async function downloadAudit() {
  exporting.value = true;
  error.value = '';
  try {
    const payload = await request('/analytics/audit-export?days=' + days.value);
    const blob = new Blob([JSON.stringify(payload, null, 2)], {type: 'application/json;charset=utf-8'});
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `ops-handover-audit-${days.value}d-${new Date().toISOString().slice(0, 10)}.json`;
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  } catch (err) {
    error.value = err.message || '导出审计记录失败';
  } finally {
    exporting.value = false;
  }
}

const maxSysCount = computed(() => Math.max(1, ...(data.value?.top_abnormal_systems || []).map(x => x.count)));
const maxRemCount = computed(() => Math.max(1, ...(data.value?.reminder_distribution || []).map(x => x.count)));

watch(days, load);
onMounted(load);
</script>

<template>
  <section class="analytics-view" aria-label="运维质量度量看板">
    <header class="analytics-toolbar panel">
      <div>
        <h2>运维质量与交接效能看板</h2>
        <p class="muted">统计近 {{ days }} 天交接准点率、确认闭环耗时、高频异常系统、变更自动化占比与告警屏蔽风险</p>
      </div>
      <div class="toolbar-actions">
        <div class="segmented" role="group" aria-label="统计周期">
          <button type="button" :class="{selected: days === 7}" @click="days = 7">近 7 天</button>
          <button type="button" :class="{selected: days === 30}" @click="days = 30">近 30 天</button>
          <button type="button" :class="{selected: days === 90}" @click="days = 90">近 90 天</button>
        </div>
        <button type="button" class="button ghost small" :disabled="loading" @click="load">刷新</button>
        <button type="button" class="button primary small" :disabled="exporting || loading" @click="downloadAudit">
          {{ exporting ? '正在导出…' : '导出合规审计包 (JSON)' }}
        </button>
      </div>
    </header>

    <p v-if="error" class="error-message" role="alert">{{ error }}</p>
    <p v-if="loading && !data" class="muted">正在汇总运维指标…</p>

    <template v-if="data">
      <!-- KPI Grid -->
      <section class="kpi-grid" aria-label="核心运维指标">
        <article class="kpi-card">
          <span class="kpi-label">交接闭环率</span>
          <strong>{{ data.kpi.completion_rate != null ? data.kpi.completion_rate + '%' : '—' }}</strong>
          <small>已确认 {{ data.kpi.confirmed_handovers }} / 总计 {{ data.kpi.total_handovers }} 班次</small>
        </article>
        <article class="kpi-card">
          <span class="kpi-label">30 分钟内准点确认率</span>
          <strong>{{ data.kpi.punctuality_rate != null ? data.kpi.punctuality_rate + '%' : '—' }}</strong>
          <small>平均确认耗时 {{ data.kpi.avg_confirm_minutes != null ? data.kpi.avg_confirm_minutes + ' 分钟' : '暂无样本' }}</small>
        </article>
        <article class="kpi-card">
          <span class="kpi-label">变更自动化占比</span>
          <strong>{{ data.kpi.change_auto_rate != null ? data.kpi.change_auto_rate + '%' : '—' }}</strong>
          <small>自动 {{ data.kpi.change_auto_count }} · 手动 {{ data.kpi.change_manual_count }}（共 {{ data.kpi.change_total }} 单）</small>
        </article>
        <article class="kpi-card" :class="{warn: data.kpi.issues_wiki_rejected > 0}">
          <span class="kpi-label">开放事项台账</span>
          <strong>{{ data.kpi.issues_open }}</strong>
          <small>值班交接展示 {{ data.kpi.issues_handover_open }} · Wiki 退回 {{ data.kpi.issues_wiki_rejected }}</small>
        </article>
        <article class="kpi-card" :class="{danger: data.kpi.overdue_silences > 0}">
          <span class="kpi-label">生效中告警屏蔽</span>
          <strong>{{ data.kpi.active_silences }}</strong>
          <small>{{ data.kpi.overdue_silences ? '⚠️ 已超期未解除 ' + data.kpi.overdue_silences + ' 条' : '无超期屏蔽项' }}</small>
        </article>
        <article class="kpi-card">
          <span class="kpi-label">台账事项闭环量</span>
          <strong>{{ Math.max(0, (data.kpi.issues_total || 0) - (data.kpi.issues_open || 0)) }}</strong>
          <small>总登记 {{ data.kpi.issues_total }} 项 · 开放 {{ data.kpi.issues_open }} 项</small>
        </article>
      </section>

      <!-- Charts Row -->
      <div class="charts-grid">
        <section class="panel chart-card">
          <header class="section-heading"><h3>Top-6 高频异常系统（巡检 + 未关闭告警 + 异常批次）</h3></header>
          <p v-if="!data.top_abnormal_systems.length" class="muted">统计周期内暂无异常系统记录。</p>
          <ul v-else class="bar-list">
            <li v-for="item in data.top_abnormal_systems" :key="item.system">
              <span class="bar-name">{{ item.system }}</span>
              <div class="bar-track"><span class="bar-fill danger" :style="{width: (item.count / maxSysCount * 100) + '%'}"></span></div>
              <strong class="bar-val">{{ item.count }} 次</strong>
            </li>
          </ul>
        </section>

        <section class="panel chart-card">
          <header class="section-heading"><h3>未确认催办次数分布</h3></header>
          <ul class="bar-list">
            <li v-for="item in data.reminder_distribution" :key="item.label">
              <span class="bar-name">{{ item.label }}</span>
              <div class="bar-track"><span class="bar-fill info" :style="{width: (item.count / maxRemCount * 100) + '%'}"></span></div>
              <strong class="bar-val">{{ item.count }} 班</strong>
            </li>
          </ul>
        </section>
      </div>

      <!-- Daily Trend -->
      <section class="panel">
        <header class="section-heading"><h3>近 14 日交接与异常趋势</h3><span class="muted">生成于 {{ timeText(data.generated_at) }}</span></header>
        <div class="table-wrap">
          <table>
            <thead>
              <tr><th>日期</th><th>交接班次</th><th>已闭环</th><th>北极星异常</th><th>大屏告警</th><th>变更总数</th><th>自动变更</th></tr>
            </thead>
            <tbody>
              <tr v-if="!data.daily_trend.length"><td colspan="7" class="muted">暂无交接趋势记录</td></tr>
              <tr v-for="row in data.daily_trend" :key="row.date">
                <td><strong>{{ row.date }}</strong></td>
                <td>{{ row.handovers }}</td>
                <td>{{ row.confirmed }}</td>
                <td>{{ row.inspections }}</td>
                <td>{{ row.alerts }}</td>
                <td>{{ row.changes }}</td>
                <td>{{ row.auto_changes }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>

      <!-- Immutable Audit Trail -->
      <section class="panel">
        <header class="section-heading"><h3>最近 30 条不可变合规审计轨迹</h3><span class="muted">含交接、退回、事项、变更进度与管控恢复</span></header>
        <div class="table-wrap">
          <table>
            <thead>
              <tr><th>时间</th><th>操作动作</th><th>对象</th><th>操作人</th><th>摘要</th></tr>
            </thead>
            <tbody>
              <tr v-if="!data.recent_audit.length"><td colspan="5" class="muted">暂无审计记录</td></tr>
              <tr v-for="row in data.recent_audit" :key="row.id">
                <td class="nowrap">{{ timeText(row.at) }}</td>
                <td><code>{{ row.action }}</code></td>
                <td>{{ row.entity_type }} / {{ row.entity_id }}</td>
                <td>{{ row.actor || 'system' }}</td>
                <td>{{ row.summary }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>
    </template>
  </section>
</template>

<style scoped>
.analytics-view { display: grid; gap: 14px; }
.analytics-toolbar { display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 12px; }
.analytics-toolbar h2 { margin: 0; font-size: 17px; color: #223956; }
.analytics-toolbar p { margin: 4px 0 0; font-size: 12px; }
.toolbar-actions { display: flex; align-items: center; flex-wrap: wrap; gap: 10px; }
.kpi-grid { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 12px; }
.kpi-card { background: #fff; border: 1px solid #dce5f0; border-radius: 10px; padding: 14px 16px; display: grid; gap: 4px; }
.kpi-card.warn { border-color: #e9c98f; background: #fffcf5; }
.kpi-card.danger { border-color: #edb4be; background: #fff7f8; }
.kpi-label { font-size: 12px; color: #61748d; }
.kpi-card strong { font-size: 26px; color: #223f66; font-variant-numeric: tabular-nums; line-height: 1.25; }
.kpi-card.danger strong { color: #b52a41; }
.kpi-card small { font-size: 11px; color: #6e8099; }
.charts-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 14px; }
.chart-card h3 { margin: 0; font-size: 14px; color: #253d5c; }
.bar-list { list-style: none; padding: 0; margin: 10px 0 0; display: grid; gap: 10px; }
.bar-list li { display: grid; grid-template-columns: 110px minmax(0, 1fr) 64px; align-items: center; gap: 10px; font-size: 12px; }
.bar-name { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; color: #344d6d; }
.bar-track { height: 10px; background: #eef3f9; border-radius: 999px; overflow: hidden; }
.bar-fill { display: block; height: 100%; border-radius: 999px; min-width: 4px; }
.bar-fill.danger { background: linear-gradient(90deg, #df6479, #b92d45); }
.bar-fill.info { background: linear-gradient(90deg, #5a91df, #2c62b8); }
.bar-val { text-align: right; color: #2c4668; font-variant-numeric: tabular-nums; }
.nowrap { white-space: nowrap; font-variant-numeric: tabular-nums; }
@media (max-width: 960px) { .kpi-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); } .charts-grid { grid-template-columns: 1fr; } }
@media (max-width: 600px) { .kpi-grid { grid-template-columns: 1fr; } }
</style>
