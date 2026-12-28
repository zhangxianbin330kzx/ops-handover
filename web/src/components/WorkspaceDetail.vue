<script setup>
import {ref, watch} from 'vue';
import {request} from '../api.js';
import {changeTitle, executionMode, durationDescription} from '../domain/changes.js';
import {summaryTone} from '../domain/overview.js';
import ChangeProgressEditor from './ChangeProgressEditor.vue';

const props = defineProps({record:Object, item:Object, mode:String, editable:Boolean, busy:Boolean, canEdit:Boolean, oldDetail:Boolean,
  rawExpanded:Boolean, rawDetail:String, activeDraft:Object, reason:String});
const emit = defineEmits(['raw','draft','save','discard','edit','progress-saved']);

const ragLoading = ref(false), ragError = ref(''), ragItems = ref(null);
watch(() => props.item?.id, () => { ragItems.value = null; ragError.value = ''; });

async function querySimilarHistory() {
  if (!props.record?.id || ragLoading.value) return;
  ragLoading.value = true;
  ragError.value = '';
  try {
    const qs = new URLSearchParams({
      system: props.item.system && props.item.system !== '未提供' ? props.item.system : '',
      q: (props.item.title || '').slice(0, 80),
    });
    const res = await request('/handovers/' + encodeURIComponent(props.record.id) + '/similar-history?' + qs);
    ragItems.value = res.items || [];
  } catch (err) {
    ragError.value = err.message || '检索相似历史异常失败';
  } finally {
    ragLoading.value = false;
  }
}
</script>

<template>
<article class="workspace-detail" aria-label="记录详情" @click.stop>
        <header class="detail-heading"><div><h3>{{ item.title }}</h3></div><span class="status-chip" :class="summaryTone(item.status)">{{ item.status }}</span></header>
        <template v-if="item.key==='changes'">
          <p v-if="changeTitle(item.raw)" class="change-full-title">{{ changeTitle(item.raw) }}</p>
          <div class="change-detail-highlight"><span class="execution-badge" :class="executionMode(item.raw?.mode).tone">{{ executionMode(item.raw?.mode).label }}</span><span>预计总耗时 <strong>{{ durationDescription(item.raw?.total_cost) }}</strong></span></div>
          <p v-if="item.raw?.basic_info_missing" class="hint">基本信息缺失：本工单仅在耗时接口中出现，已保留到“其他”，状态沿用该接口。</p>
          <dl class="record-fields"><div><dt>系统</dt><dd>{{ item.system }}</dd></div><div><dt>分组</dt><dd>{{ item.raw?.group || '未提供' }}</dd></div><div><dt>提单人</dt><dd>{{ item.raw?.beater || '未提供' }}</dd></div><div><dt>执行人</dt><dd>{{ item.raw?.executer || '未提供' }}</dd></div><div><dt>开始时间</dt><dd>{{ item.raw?.beginTime || '未提供' }}</dd></div><div><dt>结束时间</dt><dd>{{ item.raw?.endTime || '未提供' }}</dd></div></dl>
          <ChangeProgressEditor v-if="item.id!=='changes-empty' && item.raw" :raw="item.raw" :editable="editable" :actor="record?.people?.outgoing?.name || ''" @saved="emit('progress-saved')" />
        </template>
        <dl v-else class="record-fields"><div><dt>系统</dt><dd>{{ item.system }}</dd></div><div v-if="item.level && item.level!=='未提供'"><dt>级别</dt><dd><span class="status-chip" :class="summaryTone(item.level)">{{ item.level }}</span></dd></div><div><dt>时间</dt><dd>{{ item.time || '未提供' }}</dd></div></dl>
        <div v-if="reason" class="review-reason-detail">
          <strong>异常原因</strong><p class="content-text">{{ reason }}</p>
        </div>
        <div v-if="item.key!=='changes'" class="workspace-detail-content"><strong>事项详情</strong><p class="content-text">{{ item.detail || '没有补充详情' }}</p></div>
        <section v-if="['alerts','inspection'].includes(item.key) && record?.id" class="rag-box">
          <div class="rag-head">
            <strong>历史相似异常与排障案例（近 30 天 RAG）</strong>
            <button type="button" class="text-button" :disabled="ragLoading" @click="querySimilarHistory">{{ ragLoading ? '正在检索…' : ragItems ? '重新检索' : '检索相似历史' }}</button>
          </div>
          <p v-if="ragError" class="error-message">{{ ragError }}</p>
          <p v-else-if="ragItems && !ragItems.length" class="muted">近 30 天内未检索到相似历史排查记录或台账案例。</p>
          <ul v-else-if="ragItems?.length" class="rag-list">
            <li v-for="(hit, idx) in ragItems" :key="idx">
              <div class="rag-item-head">
                <span class="rag-source">{{ hit.source === 'issue_ledger' ? '事项台账' : '历史交接' }}</span>
                <strong>{{ hit.title }}</strong>
                <small class="muted">{{ hit.date }}</small>
              </div>
              <p>{{ hit.reason }}</p>
              <a v-if="hit.wiki_url" :href="hit.wiki_url" target="_blank" rel="noopener noreferrer">查看排查 Wiki ↗</a>
            </li>
          </ul>
        </section>
        <details :open="rawExpanded" @toggle="emit('raw',$event.target.open)"><summary>完整原始记录 / 日志</summary><pre v-if="rawExpanded" class="workspace-raw">{{ rawDetail }}</pre></details>
        <button v-if="item.manual_id && editable && mode!=='check'" class="text-button" :disabled="busy" @click="emit('edit',item.manual_id)">编辑补充事项</button>
        <div v-if="activeDraft && (mode==='check' || activeDraft.value!==activeDraft.saved)" class="workspace-note">
          <label :for="'workspace-note-'+item.id">核对批注（可选）</label>
          <textarea :id="'workspace-note-'+item.id" :value="activeDraft.value" @input="emit('draft',$event.target.value)" rows="4" maxlength="10000" :disabled="busy" :readonly="!editable || mode!=='check' || oldDetail" placeholder="记录核对结论或需跟进的问题"></textarea>
          <p v-if="oldDetail" class="hint">这是旧版本的批注，不能保存到当前版本。请复制需要的内容后丢弃。</p>
          <p v-else-if="!editable || mode!=='check'" class="hint">当前状态不允许保存批注。请复制需要的内容后丢弃草稿。</p>
          <div><button v-if="mode==='check' && editable" class="button primary" :disabled="!canEdit || oldDetail || activeDraft.value===activeDraft.saved" @click="emit('save')">保存批注</button><button class="text-button" :disabled="busy || activeDraft.value===activeDraft.saved" @click="emit('discard')">丢弃修改</button><span class="muted">{{ activeDraft.value!==activeDraft.saved?'尚未保存':'已保存' }}</span></div>
        </div>
        <div v-else-if="item.note?.trim()" class="workspace-note"><strong>已保存批注</strong><p class="content-text">{{ item.note }}</p></div>
</article>
</template>

<style scoped>
.workspace-detail { width:100%; max-height:none; overflow:visible; background:transparent; border:0; border-radius:0; padding:0; text-align:left; color:#435c7d; }
.workspace-detail .detail-heading { display:flex; align-items:center; justify-content:space-between; gap:12px; margin:0 0 14px; }
.detail-heading h3 { font-size:14px; line-height:1.7; margin:0; font-weight:600; overflow-wrap:anywhere; }
.workspace-detail .record-fields { display:flex; flex-wrap:wrap; gap:12px 32px; padding:0; margin:0 0 14px; font-size:12px; }
.record-fields > div { display:flex; gap:10px; min-width:150px; max-width:100%; }
.record-fields dt { color:#8190a3; flex-shrink:0; }
.record-fields dd { margin:0; overflow-wrap:anywhere; }
.workspace-detail-content { margin:0 0 14px; padding:12px 14px; background:#f0f4fa; border-radius:6px; max-height:none; overflow:visible; }
.workspace-detail-content > strong { font-size:12px; color:#516883; }
.workspace-detail-content p { margin:6px 0 0; font-size:12px; white-space:pre-wrap; overflow-wrap:anywhere; line-height:1.8; }
.rag-box { margin:0 0 12px; padding:10px 12px; background:#f7faff; border:1px solid #d9e5f4; border-radius:8px; font-size:12px; }
.rag-head { display:flex; justify-content:space-between; align-items:center; gap:8px; }
.rag-list { list-style:none; margin:8px 0 0; padding:0; display:grid; gap:8px; }
.rag-list li { background:#fff; border:1px solid #e3ebf5; border-radius:6px; padding:8px 10px; }
.rag-item-head { display:flex; align-items:baseline; gap:6px; flex-wrap:wrap; margin-bottom:4px; }
.rag-source { font-size:10px; padding:1px 5px; border-radius:4px; background:#eaf2ff; color:#2b5ca6; }
.rag-list p { margin:2px 0 4px; color:#455e7d; line-height:1.6; }
.workspace-detail > details { margin:10px 0 0; }
.workspace-detail summary { font-size:11px; color:#74869f; }
.workspace-detail .workspace-raw { margin-top:8px; max-height:none; padding:12px; font-size:11px; line-height:1.7; }
.change-detail-highlight { display:flex; align-items:center; flex-wrap:wrap; gap:18px; margin:0 0 14px; font-size:12px; }
.change-full-title { margin:0 0 12px; font-size:14px; line-height:1.65; overflow-wrap:anywhere; }
.change-detail-highlight strong { color:#314968; margin-left:8px; }
.review-reason-detail { padding:9px 12px; border-left:3px solid #86a6cf; background:#eef3fa; font-size:12px; margin-bottom:14px; }
.review-reason-detail p { margin:4px 0 0; white-space:pre-wrap; overflow-wrap:anywhere; }
.workspace-detail .workspace-note { margin-top:14px; padding-top:12px; }
.workspace-note > label { font-size:12px; }
.workspace-note textarea { font-size:12px; line-height:1.7; }
.workspace-note > div { display:flex; align-items:center; gap:12px; }
.workspace-note .button { font-size:12px; padding:7px 12px; }
</style>
