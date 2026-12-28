<script setup>
import {computed, nextTick, ref, toRef, watch} from 'vue';
import {useAiAssistant} from '../composables/useAiAssistant.js';
const props = defineProps({record:Object, active:Boolean, compact:Boolean});
const emit = defineEmits(['close','drag-start','drag-move','drag-end']);
const input=ref(null), closeButton=ref(null), transcript=ref(null);
const {status, checking, statusError, configured, draft, messages, pendingQuestion, busy, error, notice, stale,
  canSend, loadStatus, send} = useAiAssistant(toRef(props, 'record'));
const suggestions = [
  {label:'交接人员', question:'查询这次交接的最新排班，谁交班、谁接班？请说明查询时间与来源。', detail:'查询人员与排班来源'},
  {label:'事项负载', question:'查询这次交接的最新待办和告警，汇总事项负载与需要优先关注的问题。', detail:'了解数量与待跟进事项'},
  {label:'异常分析', question:'查询这次交接的最新巡检、告警与批次数据，分析异常并列出证据、可能原因和建议核查步骤。', detail:'查询异常与排查线索'},
];
const stateLabel = computed(() => checking.value ? '正在检测' : statusError.value ? '连接待核实' :
  !status.value ? '待检测' : configured.value ? '模型已配置' : '等待接入');
const shortDay = value => /^\d{4}-\d{2}-\d{2}$/.test(value || '') ? value.slice(5).replace('-', '/') : value;
const contextLabel = computed(() => props.record ? shortDay(props.record.handover_date) + ' · ' +
  (props.record.handover === 'morning' ? '早上交接' : '晚上交接') : '尚未选择交接记录');
const sourceLabel = source => source === 'sample' ? '样例' : source === 'upstream' ? '上游' : '来源待核实';
const timeLabel = value => value ? String(value).replace('T', ' ').replace(/(?:[+-]\d{2}:\d{2}|Z)$/, '') : '时间未提供';
const shortTime = (value, day) => {
  const match = typeof value === 'string' && value.match(/^(\d{4}-\d{2}-\d{2})[T ](\d{2}:\d{2})/);
  return match ? (match[1]===day?'':shortDay(match[1])+' ')+match[2] : timeLabel(value);
};
const queryStatusLabel = status => ({ok:'查询成功', unconfigured:'未接入', no_data:'未返回结果',
  error:'查询失败', unavailable_scope:'不适用此交接'})[status] || '状态待核实';
const moduleLabels = {duty:'排班', inspection:'巡检', alerts:'告警', changes:'变更', todos:'待办',
  batch:'批次', online:'流量', maintenance:'维护通告', alert_events:'生产事件', rights:'高权工单', handover:'交接'};

function choose(question) { draft.value = question; input.value?.focus(); }
async function submit() { await send(); if (props.active) { await nextTick(); input.value?.focus(); } }
function keydown(event) {
  if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) { event.preventDefault(); submit(); }
}
watch(() => props.active, async value => {
  if (!value) return;
  loadStatus();
  await nextTick();
  if (props.active) (props.record ? input.value : closeButton.value)?.focus();
}, {immediate:true});
watch([() => messages.value.length, pendingQuestion, error, notice], async () => {
  await nextTick();
  if (transcript.value) transcript.value.scrollTop = transcript.value.scrollHeight;
});
</script>

<template>
    <section id="ops-ai-panel" class="ai-panel" :class="{'is-compact':compact}" role="dialog" aria-modal="false" aria-labelledby="ops-ai-title">
      <header class="ai-heading" @pointerdown="emit('drag-start',$event)" @pointermove="emit('drag-move',$event)" @pointerup="emit('drag-end',$event)" @pointercancel="emit('drag-end',$event)" @lostpointercapture="emit('drag-end',$event)">
        <span class="ai-sigil" aria-hidden="true"><svg viewBox="0 0 32 32"><path d="M16 3 28 10v12L16 29 4 22V10Z" /><path d="M16 9 23 13v6l-7 4-7-4v-6Z" /><path d="M16 3v6m12 1-5 3m5 9-5-3M16 29v-6M4 22l5-3M4 10l5 3" /></svg></span>
        <div class="ai-heading-copy"><h2 id="ops-ai-title">值班助手 <span>AI</span></h2></div>
        <button ref="closeButton" type="button" class="ai-icon-button" aria-label="收起值班助手" @click="emit('close')"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="m6 6 12 12M18 6 6 18" /></svg></button>
      </header>
      <div class="ai-connection" :class="{ready:configured && !checking,failed:statusError}">
        <span><i aria-hidden="true"></i>{{ stateLabel }}</span>
        <button type="button" :disabled="checking || busy" @click="loadStatus">{{ checking?'检测中…':'重新检测' }}</button>
      </div>
      <div class="ai-context">
        <strong>{{ contextLabel }}</strong>
        <span v-if="record && record.snapshot?.source!=='upstream'" class="ai-source">{{ sourceLabel(record.snapshot?.source) }}</span>
        <span v-if="record" class="ai-collected" :title="timeLabel(record.snapshot?.fetched_at)">采集 {{ shortTime(record.snapshot?.fetched_at,record.handover_date) }}</span>
      </div>
      <div ref="transcript" class="ai-transcript" role="log" aria-label="助手对话" aria-live="polite" aria-relevant="additions text">
        <div v-if="!messages.length && !busy" class="ai-welcome">
          <h3>让交接脉络更清晰</h3>
          <p>查询排班、待办和异常，梳理交接重点。</p>
          <div class="ai-suggestions">
            <button v-for="(item,index) in suggestions" :key="item.label" type="button" :style="{'--ai-stagger':index}" :disabled="!record || busy || stale" @click="choose(item.question)">
              <span class="ai-suggestion-number">0{{ index+1 }}</span><span class="ai-suggestion-copy"><strong>{{ item.label }}</strong><small>{{ item.detail }}</small></span><span class="ai-arrow" aria-hidden="true">↗</span>
            </button>
          </div>
        </div>
        <p v-if="notice" class="ai-notice" role="status">{{ notice }}</p>
        <article v-for="(message,index) in messages" :key="index" class="ai-message" :class="message.role">
          <span class="ai-message-author">{{ message.role==='user'?'你':'OPS · 值班助手' }}</span>
          <p class="ai-message-text">{{ message.content }}</p>
          <template v-if="message.context">
            <div class="ai-answer-context" :title="timeLabel(message.context.collected_at)">{{ sourceLabel(message.context.source) }} · 快照 {{ shortTime(message.context.collected_at,message.context.handover_date) }}</div>
            <p v-if="message.context.truncated" class="ai-truncated">本次分析仅包含部分记录，请结合完整明细核查。</p>
            <section v-if="message.queries?.length" class="ai-queries" aria-label="本次查询">
              <h4>本次查询</h4>
              <ul><li v-for="(query,queryIndex) in message.queries" :key="query.module+'-'+queryIndex">
                <div class="ai-query-heading"><strong>{{ query.label }}</strong><span class="ai-query-status" :class="query.status">{{ queryStatusLabel(query.status) }}</span></div>
                <p class="ai-query-time"><span :class="{'ai-query-sample':query.source==='sample'}">{{ query.source==='sample'?'样例查询':'上游查询' }}</span> · 查询于 {{ timeLabel(query.queried_at) }}</p>
                <p v-if="query.truncated" class="ai-query-limited">查询结果仅纳入部分记录。</p>
                <details><summary>查询范围</summary><p>{{ query.scope.handover_date }} · {{ query.scope.handover==='morning'?'早上交接':'晚上交接' }}</p></details>
              </li></ul>
            </section>
            <details v-if="message.evidence.length" class="ai-evidence"><summary>来源依据 <span>{{ message.evidence.length }}</span></summary><ol><li v-for="(item,evidenceIndex) in message.evidence" :key="item.id+'-'+evidenceIndex"><span>{{ moduleLabels[item.module] || item.module }}</span><strong>{{ item.title }}</strong><small>{{ item.id }}</small></li></ol></details>
          </template>
        </article>
        <template v-if="busy"><article class="ai-message user"><span class="ai-message-author">你</span><p class="ai-message-text">{{ pendingQuestion }}</p></article><div class="ai-thinking" role="status"><span class="ai-thinking-cube" aria-hidden="true"><i></i><i></i><i></i><i></i></span>正在分析，必要时只读查询最新数据…</div></template>
        <div v-if="error" class="ai-error" role="alert"><p>{{ error }}</p><button v-if="!stale" type="button" :disabled="!canSend" @click="submit">重试此问题</button></div>
      </div>
      <form class="ai-composer" @submit.prevent="submit">
        <p v-if="statusError" class="ai-service-note is-error" role="status">{{ statusError }}</p>
        <p v-else-if="status && !configured" class="ai-service-note" role="status">{{ status.message || '内网模型尚未接入，配置完成后即可提问。' }}</p>
        <p v-else-if="!record" class="ai-service-note">请先打开一条交接记录，再开始提问。</p>
        <label class="ai-input-label" for="ops-ai-question">向值班助手提问</label>
        <div class="ai-input-wrap"><textarea id="ops-ai-question" ref="input" v-model="draft" rows="2" maxlength="2000" :disabled="!record || busy || stale" :placeholder="configured?'问问这次交接需要关注什么…':'模型待接入，可先选择一个问题'" @keydown="keydown"></textarea><button type="submit" class="ai-send" :disabled="!canSend" :aria-label="busy?'正在分析':'发送问题'"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="m12 19 0-14m-6 6 6-6 6 6" /></svg></button></div>
        <div class="ai-composer-meta"><span>Enter 发送 · Shift + Enter 换行</span><span>{{ draft.length }}/2000</span></div>
      </form>
      <footer class="ai-footer"><span aria-hidden="true">◇</span> 只读查询 · 结果供核查</footer>
    </section>
</template>

<style scoped>
.ai-panel *{box-sizing:border-box}.ai-panel button,.ai-panel textarea{font:inherit}.ai-panel button{cursor:pointer}.ai-panel button:disabled{cursor:default;opacity:.5}.ai-panel button:focus-visible,.ai-panel summary:focus-visible{outline:2px solid var(--ai-blue);outline-offset:3px}.ai-panel svg{fill:none;stroke:currentColor;stroke-width:1.5;stroke-linecap:round;stroke-linejoin:round}
.ai-heading{touch-action:none;cursor:grab;user-select:none;display:flex;align-items:center;gap:10px;padding:15px 18px 10px;flex:none}.ai-heading-copy{flex:1}.ai-heading h2{display:flex;align-items:center;gap:8px;margin:0;font-size:14px;font-weight:600;color:#1b2d4b}.ai-heading h2>span{font-size:10px;font-weight:500;line-height:1.4;border:1px solid #d7e3f7;border-radius:4px;padding:1px 5px;background:#f3f7ff;color:#5375ad}.ai-sigil{display:grid;place-items:center;width:32px;height:32px;border:1px solid #dce7fb;border-radius:9px;background:linear-gradient(145deg,#f5f8ff,#eaf1ff);color:var(--ai-blue);box-shadow:inset 0 1px 0 #fff}.ai-sigil svg{width:20px;height:20px}.ai-icon-button{display:grid;place-items:center;width:30px;height:30px;border:0;border-radius:7px;background:transparent;color:#7890ad;transition:background .15s,color .15s,transform .18s var(--ai-spring)}.ai-icon-button:hover{background:#edf2fa;color:#29466e;transform:rotate(90deg)}.ai-icon-button svg{width:17px;height:17px}
.ai-connection{display:flex;align-items:center;justify-content:space-between;margin:0 18px 12px;font-size:12px;color:#7c6a45}.ai-connection>span{display:flex;align-items:center;gap:6px}.ai-connection i{width:6px;height:6px;border-radius:50%;background:#b28a45;box-shadow:0 0 0 3px #b28a4524}.ai-connection.ready{color:#39745d}.ai-connection.ready i{background:#3e8a6c;box-shadow:0 0 0 3px #3e8a6c24}.ai-connection.failed{color:#a85550}.ai-connection.failed i{background:#bb655e;box-shadow:0 0 0 3px #bb655e24}.ai-connection button{padding:0;border:0;background:none;color:#4777bd;font-size:12px}.ai-context{display:flex;flex-wrap:wrap;gap:5px 9px;align-items:center;padding:10px 18px;border-block:1px solid var(--ai-line);background:#f5f8fc;font-size:11px;color:#6d82a0}.ai-context strong{font-size:12px;font-weight:500;color:#365477}.ai-context .ai-source{padding:1px 5px;border:1px solid #eadfc9;border-radius:4px;background:#fff9ef;color:#8b7349;font-size:10px}.ai-context .ai-collected{margin-left:auto;color:#72849e;font-size:11px;font-variant-numeric:tabular-nums}
.ai-transcript{min-height:0;flex:1;overflow:auto;overscroll-behavior:contain;padding:18px;scrollbar-width:thin;scrollbar-color:#c5d2e4 #f7f9fc;background:#fff}.ai-welcome{text-align:left;padding:0;animation:ai-item-rise .32s var(--ai-spring) both}.ai-welcome h3{font-size:14px;font-weight:600;color:#29466e;margin:0 0 6px}.ai-welcome>p{font-size:12px;line-height:1.7;color:var(--ai-muted);margin:0 0 13px}.ai-suggestions{display:grid;gap:7px;text-align:left}.ai-suggestions button{display:flex;align-items:center;gap:10px;text-align:left;width:100%;min-height:44px;padding:9px 12px;border:1px solid #e0e7f1;border-radius:9px;background:#f8fafd;color:#365477;animation:ai-item-rise .38s var(--ai-spring) calc(var(--ai-stagger,0) * 65ms + 60ms) both;transition:background .18s,border-color .18s,transform .2s var(--ai-spring),box-shadow .2s}.ai-suggestions button:hover:not(:disabled){background:#edf3fd;border-color:#aec5e8;transform:translateX(3px);box-shadow:0 3px 10px #2b508a12}.ai-suggestion-number{display:grid;place-items:center;flex:none;width:24px;height:24px;border-radius:6px;background:#eaf0fa;font-size:11px;color:#6d88ae;font-variant-numeric:tabular-nums;transition:background .18s,color .18s}.ai-suggestions button:hover:not(:disabled) .ai-suggestion-number{background:#dbe7fb;color:#2f5ca8}.ai-suggestion-copy{display:flex;align-items:center;flex-wrap:wrap;gap:2px 9px}.ai-suggestions strong{font-size:13px;font-weight:500;color:#2d4b73}.ai-suggestions small{font-size:11px;color:#7487a1}.ai-arrow{margin-left:auto;font-size:16px;color:#7f9abc;transition:transform .2s var(--ai-spring),color .2s}.ai-suggestions button:hover:not(:disabled) .ai-arrow{transform:translate(2px,-2px);color:#3267df}
.ai-message{margin:0 0 20px;text-align:left;overflow-wrap:anywhere;animation:ai-item-rise .32s var(--ai-spring) both}.ai-message-author{display:block;font-size:11px;color:#6882a4;margin-bottom:7px}.ai-message-text{font-size:13px;line-height:1.85;white-space:pre-wrap;margin:0;color:#354c6b}.ai-message.user{margin-left:27px;transform-origin:right bottom}.ai-message.user .ai-message-author{text-align:right;color:#7a8da6}.ai-message.user .ai-message-text{padding:10px 13px;border:1px solid #dbe6f8;border-radius:10px 3px 10px 10px;background:#edf3fd;color:#2f507d}.ai-answer-context{font-size:11px;line-height:1.7;color:#7286a2;margin-top:12px;padding-top:9px;border-top:1px solid var(--ai-line)}.ai-evidence{margin-top:9px;border:1px solid var(--ai-line);border-radius:8px;padding:9px 10px;background:#f8fafd}.ai-evidence summary{cursor:pointer;font-size:12px;color:#516d94}.ai-evidence summary>span{font-size:11px;margin-left:5px;color:#4776bb}.ai-evidence ol{margin:9px 0 0;padding-left:16px}.ai-evidence li{font-size:12px;color:#7487a1;margin:9px 0;line-height:1.65}.ai-evidence li>span{color:#4776bb;margin-right:6px}.ai-evidence strong{font-weight:400;color:#435d7e}.ai-evidence small{display:block;font-size:11px;color:#7b8ea8;margin-top:3px}.ai-thinking{display:flex;align-items:center;gap:10px;font-size:12px;color:#567296;padding:6px 11px;margin:0 0 15px;border:1px solid #e1ebf8;border-radius:9px;background:linear-gradient(90deg,#f5f9ff,#eef4ff,#f5f9ff);background-size:200% 100%;animation:ai-item-rise .28s var(--ai-spring) both,ai-thinking-shimmer 2.4s linear infinite}.ai-thinking-cube{display:grid;grid-template-columns:repeat(2,5px);gap:2px;transform:rotate(45deg);flex:none;margin-inline:2px}.ai-thinking-cube i{width:5px;height:5px;border:1px solid #4d7fe0;border-radius:1px;background:#72b6ff44;animation:ai-cube-matrix 1.2s ease-in-out infinite}.ai-thinking-cube i:nth-child(2){animation-delay:.18s}.ai-thinking-cube i:nth-child(4){animation-delay:.36s}.ai-thinking-cube i:nth-child(3){animation-delay:.54s}.ai-error,.ai-notice,.ai-truncated{font-size:12px;line-height:1.75;border-radius:8px;padding:9px 11px;margin:10px 0;color:#8a6a37;background:#fff9ed;border:1px solid #efe2c7;overflow-wrap:anywhere;animation:ai-item-rise .28s var(--ai-spring) both}.ai-error{color:#a24e4e;background:#fff5f4;border-color:#efd8d5}.ai-error p{margin:0}.ai-error button{margin-top:8px;padding:4px 9px;border:1px solid #dcb9b4;border-radius:5px;background:#fff;color:#9c5350;font-size:12px}
.ai-queries{margin-top:12px;padding:10px 11px;border:1px solid var(--ai-line);border-radius:8px;background:#f8fafd}.ai-queries h4{font-size:12px;font-weight:600;color:#435f83;margin:0 0 8px}.ai-queries ul{list-style:none;padding:0;margin:0}.ai-queries li+li{border-top:1px solid var(--ai-line);margin-top:9px;padding-top:9px}.ai-query-heading{display:flex;align-items:center;justify-content:space-between;gap:8px}.ai-query-heading strong{font-size:12px;font-weight:500;color:#425d80}.ai-query-status{flex:none;font-size:10px;line-height:1.6;padding:1px 6px;border-radius:4px;color:#7a6948;background:#f4eddf}.ai-query-status.ok{color:#39745d;background:#eaf4ee}.ai-query-status.error{color:#a24e4e;background:#fbeceb}.ai-query-time{font-size:11px;line-height:1.7;color:#7286a2;margin:5px 0 0}.ai-query-sample{color:#8a7145}.ai-query-limited{font-size:11px;line-height:1.7;color:#8a7145;margin:3px 0 0}.ai-queries details{margin-top:5px;font-size:11px;color:#7187a5}.ai-queries summary{cursor:pointer;width:fit-content}.ai-queries details p{margin:5px 0 0;line-height:1.7}
.ai-composer{padding:12px 16px 8px;border-top:1px solid var(--ai-line);background:#f8fafc;flex:none}.ai-service-note{font-size:12px;line-height:1.75;color:#8a7145;margin:0 0 9px;overflow-wrap:anywhere}.ai-service-note.is-error{color:#a65c53}.ai-input-label{position:absolute;width:1px;height:1px;overflow:hidden;clip-path:inset(50%)}.ai-input-wrap{position:relative;border:1px solid #cdd9ea;border-radius:9px;background:#fff;transition:border-color .18s,box-shadow .18s}.ai-input-wrap:focus-within{border-color:#789ee3;box-shadow:0 0 0 3px #3267df14}.ai-input-wrap textarea{display:block;width:100%;min-height:74px;max-height:140px;resize:vertical;padding:11px 49px 11px 12px;border:0;outline:0!important;border-radius:9px;background:transparent;color:#304a6e;font-size:13px;line-height:1.75;box-shadow:none}.ai-input-wrap textarea::placeholder{color:#8395af}.ai-input-wrap textarea:disabled{opacity:.65;resize:none}.ai-send{position:absolute;right:9px;bottom:10px;width:30px;height:30px;display:grid;place-items:center;border:1px solid var(--ai-blue);border-radius:7px;background:var(--ai-blue);color:#fff;transition:background .15s,border-color .15s,transform .18s var(--ai-spring)}.ai-send:hover:not(:disabled){background:#285acb;border-color:#285acb;transform:translateY(-1px)}.ai-send:active:not(:disabled){transform:scale(.93)}.ai-send:disabled{background:#e8eef7;border-color:#dde5f0;color:#93a7c3;opacity:1}.ai-send svg{width:18px;height:18px;stroke-width:1.8}.ai-composer-meta{display:flex;justify-content:space-between;gap:8px;font-size:11px;color:#7c8fa9;margin-top:7px}.ai-footer{text-align:center;font-size:11px;padding:2px 16px 12px;background:#f8fafc;color:#7b8ea7;flex:none}.ai-footer>span{color:#7594bd;margin-right:3px}
@keyframes ai-item-rise{from{opacity:0;transform:translateY(8px) scale(.985)}to{opacity:1;transform:translateY(0) scale(1)}}
@keyframes ai-cube-matrix{0%,100%{transform:scale(.78);opacity:.45;background:#72b6ff33}50%{transform:scale(1.18);opacity:1;background:#4c8dff;box-shadow:0 0 6px #5da0ff}}
@keyframes ai-thinking-shimmer{to{background-position:-200% 0}}
@media(max-width:600px){.ai-panel{width:calc(var(--app-viewport-width) - 24px);height:min(606px,calc(var(--app-viewport-height) - 98px - env(safe-area-inset-bottom)));bottom:64px;border-radius:12px}.ai-heading{padding:13px 16px 9px}.ai-context{padding:9px 16px}.ai-connection{margin-inline:16px}.ai-transcript{padding:17px 16px}.ai-welcome>p{margin-bottom:14px}.ai-input-wrap textarea{font-size:16px}.ai-composer-meta{font-size:10px}}
@media(max-height:650px){.ai-welcome>p{margin-bottom:11px}.ai-suggestions button{padding:8px 10px}.ai-heading{padding-block:10px}.ai-context{padding-block:7px}.ai-panel{min-height:0}}
.is-compact .ai-heading{padding-block:7px}.is-compact .ai-connection{margin-bottom:6px}.is-compact .ai-context{padding-block:5px}.is-compact .ai-transcript{padding:10px 16px}.is-compact .ai-composer{padding-top:7px;padding-bottom:4px}.is-compact .ai-service-note{font-size:11px;line-height:1.5;margin-bottom:5px}.is-compact .ai-input-wrap textarea{min-height:48px;height:48px;padding-block:6px}.is-compact .ai-composer-meta{margin-top:3px;font-size:10px}.is-compact .ai-footer{padding-bottom:5px;font-size:10px}
@media(prefers-reduced-motion:reduce){.ai-panel *,.ai-panel *::before,.ai-panel *::after{animation:none!important;transition:none!important}}
</style>
