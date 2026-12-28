<script setup>
import {computed, onBeforeUnmount, onMounted, reactive, ref, watch} from 'vue';
import {request} from '../api.js';
import {timeText} from '../domain/handover.js';

const emit = defineEmits(['dirty']);

const loading = ref(false);
const saving = ref(false);
const testing = ref(false);
const error = ref('');
const info = ref('');
const testResult = ref(null);
const saved = ref(null);

const form = reactive({
  enabled: false,
  url: '',
  model: '',
  api_key: '',
  clear_api_key: false,
  max_tokens: 16384,
  stream: true,
  enable_thinking: true,
  thinking_style: 'chat_template_kwargs',
  response_format: 'prompt',
});

const THINKING_STYLE_OPTIONS = [
  {value: 'chat_template_kwargs', label: 'chat_template_kwargs（vLLM / Qwen3 常用）'},
  {value: 'thinking', label: 'thinking（type: enabled / disabled）'},
  {value: 'enable_thinking', label: 'enable_thinking（顶层布尔字段）'},
  {value: 'omit', label: '不传递思考参数（标准 OpenAI 协议）'},
];

const RESPONSE_FORMAT_OPTIONS = [
  {value: 'prompt', label: 'Prompt 约束 JSON（兼容性最高）'},
  {value: 'json_object', label: 'response_format: json_object（模型原生 JSON 模式）'},
];

const MODEL_PRESETS = [
  {
    label: 'DeepSeek 对话（deepseek-chat）',
    url: 'https://api.deepseek.com/v1/chat/completions',
    model: 'deepseek-chat',
    thinking_style: 'omit',
    enable_thinking: false,
    response_format: 'json_object',
  },
  {
    label: 'DeepSeek 深度思考（deepseek-reasoner）',
    url: 'https://api.deepseek.com/v1/chat/completions',
    model: 'deepseek-reasoner',
    thinking_style: 'omit',
    enable_thinking: true,
    response_format: 'prompt',
  },
  {
    label: '内网 vLLM / Qwen3',
    url: 'https://llm-gateway.example.invalid/v1/chat/completions',
    model: 'Qwen3-32B',
    thinking_style: 'chat_template_kwargs',
    enable_thinking: true,
    response_format: 'prompt',
  },
];

function applyPreset(preset) {
  form.enabled = true;
  form.url = preset.url;
  form.model = preset.model;
  form.thinking_style = preset.thinking_style;
  form.enable_thinking = preset.enable_thinking;
  form.response_format = preset.response_format;
}

const resolvedUrlPreview = computed(() => {
  const raw = form.url.trim();
  if (!/^https?:\/\/[^/\s]+/i.test(raw)) return '';
  try {
    const u = new URL(raw);
    const p = u.pathname.replace(/\/+$/, '');
    if (!p) return raw.replace(/\/+$/, '') + '/v1/chat/completions';
    if (p.toLowerCase().endsWith('/v1')) return raw.replace(/\/+$/, '') + '/chat/completions';
    return raw;
  } catch { return raw; }
});

function applyFromSaved(data) {
  saved.value = data;
  form.enabled = Boolean(data.enabled);
  form.url = data.url || '';
  form.model = data.model || '';
  // 永远不在前端表单回填明文密钥；仅接收本次新输入的覆盖密钥。
  form.api_key = '';
  form.clear_api_key = false;
  form.max_tokens = data.max_tokens ?? 16384;
  form.stream = data.stream !== false;
  form.enable_thinking = data.enable_thinking !== false;
  form.thinking_style = data.thinking_style || 'chat_template_kwargs';
  form.response_format = data.response_format || 'prompt';
}

async function load() {
  loading.value = true;
  error.value = '';
  try {
    const data = await request('/settings/ai');
    applyFromSaved(data);
  } catch (err) {
    error.value = err.message || '读取 AI 大模型配置失败';
  } finally {
    loading.value = false;
  }
}

const dirty = computed(() => {
  if (!saved.value) return false;
  return (
    form.enabled !== Boolean(saved.value.enabled) ||
    form.url.trim() !== (saved.value.url || '') ||
    form.model.trim() !== (saved.value.model || '') ||
    form.api_key.trim() !== '' ||
    form.clear_api_key ||
    Number(form.max_tokens) !== (saved.value.max_tokens ?? 16384) ||
    form.stream !== (saved.value.stream !== false) ||
    form.enable_thinking !== (saved.value.enable_thinking !== false) ||
    form.thinking_style !== (saved.value.thinking_style || 'chat_template_kwargs') ||
    form.response_format !== (saved.value.response_format || 'prompt')
  );
});

const willHaveKey = computed(() => {
  if (form.clear_api_key) return false;
  if (form.api_key.trim()) return true;
  return Boolean(saved.value?.api_key_configured);
});

const validation = computed(() => {
  const url = form.url.trim();
  if (url && !/^https?:\/\/[^/\s]+/i.test(url)) return '模型接口地址须以 http:// 或 https:// 开头。';
  const maxTokens = Number(form.max_tokens);
  if (!Number.isInteger(maxTokens) || maxTokens < 1 || maxTokens > 131072) return '单次最大输出 Token 须为 1—131072 的整数。';
  if (form.enabled) {
    if (!url) return '启用 AI 助手前，请填写模型接口地址。';
    if (!form.model.trim()) return '启用 AI 助手前，请填写模型名称。';
    if (!willHaveKey.value) return '启用 AI 助手前，请填写 API Key。';
  }
  return '';
});

function restore() {
  if (saved.value) applyFromSaved(saved.value);
  error.value = '';
  info.value = '';
}

async function save() {
  if (saving.value || loading.value || !saved.value || validation.value || !dirty.value) return;
  saving.value = true;
  error.value = '';
  info.value = '';
  testResult.value = null;
  try {
    const body = {
      enabled: form.enabled,
      url: form.url.trim(),
      model: form.model.trim(),
      max_tokens: Number(form.max_tokens),
      stream: form.stream,
      enable_thinking: form.enable_thinking,
      thinking_style: form.thinking_style,
      response_format: form.response_format,
      clear_api_key: form.clear_api_key,
      expected_version: saved.value.version,
    };
    if (form.api_key.trim() && !form.clear_api_key) {
      body.api_key = form.api_key.trim();
    }
    const updated = await request('/settings/ai', {method: 'PUT', body});
    applyFromSaved(updated);
    info.value = 'AI 大模型配置已保存并立即生效（API Key 已在服务端隐藏保存，前端不回显明文）。';
  } catch (err) {
    error.value = err.message || '保存 AI 大模型配置失败';
  } finally {
    saving.value = false;
  }
}

async function resetToFileDefaults() {
  if (saving.value || loading.value || !saved.value) return;
  saving.value = true;
  error.value = '';
  info.value = '';
  testResult.value = null;
  try {
    const updated = await request('/settings/ai', {
      method: 'PUT',
      body: {expected_version: saved.value.version, reset_to_config: true},
    });
    applyFromSaved(updated);
    info.value = '已恢复使用服务端配置文件默认设置。';
  } catch (err) {
    error.value = err.message || '恢复默认失败';
  } finally {
    saving.value = false;
  }
}

async function runTest() {
  if (testing.value || saving.value || dirty.value) return;
  testing.value = true;
  error.value = '';
  testResult.value = null;
  try {
    testResult.value = await request('/settings/ai/test', {method: 'POST', body: {}});
  } catch (err) {
    error.value = err.message || '连通性测试失败';
  } finally {
    testing.value = false;
  }
}

watch(dirty, value => emit('dirty', value), {immediate: true});
onBeforeUnmount(() => emit('dirty', false));
onMounted(load);
</script>

<template>
  <section class="panel ai-settings" aria-labelledby="ai-settings-title">
    <header class="section-heading">
      <div>
        <h2 id="ai-settings-title">AI 大模型配置（值班助手）</h2>
        <p class="muted">支持在页面直接配置内网/OpenAI 兼容大模型，无需重启服务；API Key 仅服务端加密隐藏存储，前端永不回显明文。</p>
      </div>
      <div class="ai-header-actions">
        <span v-if="saved" class="status-chip" :class="saved.configured ? 'success' : 'warning'">
          {{ saved.configured ? '已启用 · 就绪' : saved.enabled ? '配置待完善' : '未启用' }}
        </span>
        <button type="button" class="button ghost small" :disabled="loading || saving" @click="load">重新读取</button>
      </div>
    </header>

    <p v-if="loading && !saved" class="muted">正在读取 AI 模型配置…</p>
    <p v-if="error" class="error-message" role="alert">{{ error }}</p>
    <p v-else-if="info" class="success-inline" role="status">{{ info }}</p>

    <form v-if="saved" class="ai-form" @submit.prevent="save">
      <div class="ai-meta-bar">
        <label class="ai-switch">
          <input v-model="form.enabled" type="checkbox" :disabled="saving" />
          启用值班 AI 助手（允许对当前交接快照及白名单接口做只读分析）
        </label>
        <span class="muted">
          配置来源：{{ saved.source === 'saved' ? '页面保存' : '服务端默认文件' }}
          <template v-if="saved.updated_at"> · 更新于 {{ timeText(saved.updated_at) }}</template>
        </span>
      </div>

      <div class="preset-row">
        <span class="preset-label">快速填入常用配置：</span>
        <button v-for="preset in MODEL_PRESETS" :key="preset.label" type="button" class="preset-chip" :disabled="saving" @click="applyPreset(preset)">{{ preset.label }}</button>
      </div>

      <div class="form-grid ai-grid">
        <label class="full" for="ai-url">
          模型接口地址（支持填写 Base URL 如 https://api.deepseek.com 或完整 /v1/chat/completions 地址）
          <input
            id="ai-url"
            v-model="form.url"
            type="url"
            maxlength="500"
            autocomplete="off"
            placeholder="例如：https://api.deepseek.com 或 https://api.deepseek.com/v1/chat/completions"
            :disabled="saving"
          />
          <small v-if="resolvedUrlPreview && resolvedUrlPreview !== form.url.trim()" class="resolved-hint">自动补全为：<code>{{ resolvedUrlPreview }}</code></small>
        </label>

        <label for="ai-model">
          模型名称（Model ID）
          <input
            id="ai-model"
            v-model="form.model"
            type="text"
            maxlength="200"
            autocomplete="off"
            placeholder="例如：Qwen3-32B / DeepSeek-R1 / gpt-4o"
            :disabled="saving"
          />
        </label>

        <label for="ai-key">
          API Key（仅写入，永不明文回显）
          <input
            id="ai-key"
            v-model="form.api_key"
            type="password"
            maxlength="512"
            autocomplete="new-password"
            spellcheck="false"
            :disabled="saving || form.clear_api_key"
            :placeholder="saved.api_key_configured ? '已安全隐藏（留空保持当前密钥，输入新值可覆盖）' : '输入 API Key（保存后前端不可查看明文）'"
          />
        </label>
      </div>

      <div class="key-security-strip">
        <span v-if="saved.api_key_configured && !form.clear_api_key" class="key-badge ok">
          🔒 已安全保存密钥（{{ saved.api_key_masked }} · 来源：{{ saved.api_key_source === 'saved' ? '页面配置' : '服务端配置' }}）
        </span>
        <span v-else class="key-badge empty">🔓 当前未配置 API Key</span>
        <label v-if="saved.api_key_configured" class="clear-key-toggle">
          <input v-model="form.clear_api_key" type="checkbox" :disabled="saving" />
          保存时清除当前密钥
        </label>
      </div>

      <details class="advanced-params">
        <summary>高级协议参数（流式 / 思考模式 / Token 上限 / JSON 格式）</summary>
        <div class="form-grid ai-grid advanced-grid">
          <label for="ai-max-tokens">
            单次最大生成 Token（1—131072）
            <input id="ai-max-tokens" v-model.number="form.max_tokens" type="number" min="1" max="131072" step="1" :disabled="saving" />
          </label>
          <label for="ai-thinking-style">
            思考参数协议（thinking_style）
            <select id="ai-thinking-style" v-model="form.thinking_style" :disabled="saving">
              <option v-for="opt in THINKING_STYLE_OPTIONS" :key="opt.value" :value="opt.value">{{ opt.label }}</option>
            </select>
          </label>
          <label for="ai-response-format">
            JSON 输出协议（response_format）
            <select id="ai-response-format" v-model="form.response_format" :disabled="saving">
              <option v-for="opt in RESPONSE_FORMAT_OPTIONS" :key="opt.value" :value="opt.value">{{ opt.label }}</option>
            </select>
          </label>
          <div class="checkbox-stack">
            <label class="inline-check"><input v-model="form.stream" type="checkbox" :disabled="saving" />启用 SSE 流式读取（推荐）</label>
            <label class="inline-check"><input v-model="form.enable_thinking" type="checkbox" :disabled="saving" />启用模型深度思考（enable_thinking）</label>
          </div>
        </div>
      </details>

      <p v-if="validation" class="error-message" role="alert">{{ validation }}</p>

      <div v-if="testResult" class="test-result" :class="testResult.ok ? 'ok' : 'fail'" role="status">
        <strong>{{ testResult.ok ? '✓ 连通性测试通过' : '✕ 连通性测试未通过' }}</strong>
        <span>{{ testResult.message }}</span>
      </div>

      <div class="form-actions">
        <span v-if="dirty" class="muted" role="status">有未保存修改</span>
        <button
          v-if="saved.source === 'saved'"
          type="button"
          class="button ghost small"
          :disabled="saving || testing"
          @click="resetToFileDefaults"
        >
          恢复服务端默认
        </button>
        <button
          type="button"
          class="button ghost"
          :disabled="testing || saving || dirty || !saved.configured"
          :title="dirty ? '请先保存修改后再测试连通性' : ''"
          @click="runTest"
        >
          {{ testing ? '正在测试连通性…' : '测试模型连通性' }}
        </button>
        <button type="button" class="button ghost" :disabled="saving || !dirty" @click="restore">撤销修改</button>
        <button type="submit" class="button primary" :disabled="saving || !!validation || !dirty">
          {{ saving ? '正在保存…' : '保存 AI 配置' }}
        </button>
      </div>
    </form>
  </section>
</template>

<style scoped>
.ai-settings { display: grid; gap: 12px; }
.ai-settings h2 { margin: 0; font-size: 16px; color: #223956; }
.ai-settings header p { margin: 4px 0 0; font-size: 12px; }
.ai-header-actions { display: flex; align-items: center; gap: 8px; flex: none; }
.ai-form { display: grid; gap: 12px; }
.ai-meta-bar { display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 8px; padding: 8px 12px; background: #f6f9fd; border: 1px solid #e0e8f3; border-radius: 8px; font-size: 12px; }
.ai-switch { display: inline-flex; align-items: center; gap: 8px; font-weight: 600; color: #243e5e; cursor: pointer; }
.ai-grid { max-width: 820px; }
.ai-grid .full { grid-column: 1 / -1; }
.preset-row { display: flex; align-items: center; flex-wrap: wrap; gap: 6px; font-size: 12px; }
.preset-label { color: #5b708b; }
.preset-chip { border: 1px solid #c9d9ee; background: #f2f7ff; color: #2457a6; border-radius: 999px; padding: 3px 10px; font-size: 11.5px; cursor: pointer; }
.preset-chip:hover:not(:disabled) { background: #e3efff; }
.resolved-hint { display: block; margin-top: 4px; font-size: 11.5px; color: #2b63a8; font-weight: 400; }
.key-security-strip { display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 8px; max-width: 820px; padding: 8px 12px; border-radius: 8px; background: #f8fafc; border: 1px dashed #cfdceb; font-size: 12px; }
.key-badge.ok { color: #1f744d; font-weight: 600; }
.key-badge.empty { color: #7b6639; }
.clear-key-toggle { display: inline-flex; align-items: center; gap: 6px; color: #ad2d42; cursor: pointer; font-size: 12px; }
.advanced-params { max-width: 820px; border: 1px solid #e1e9f3; border-radius: 8px; padding: 8px 12px; background: #fbfdff; font-size: 12px; }
.advanced-params summary { cursor: pointer; color: #395b84; font-weight: 500; }
.advanced-grid { margin-top: 10px; }
.checkbox-stack { display: flex; flex-direction: column; justify-content: center; gap: 8px; }
.inline-check { display: inline-flex; align-items: center; gap: 7px; font-size: 12px; color: #3a5473; cursor: pointer; }
.success-inline { margin: 0; padding: 8px 12px; border-radius: 7px; background: #edf8f2; border: 1px solid #bde2ce; color: #1b6d47; font-size: 12.5px; }
.test-result { display: flex; align-items: baseline; flex-wrap: wrap; gap: 8px; padding: 9px 12px; border-radius: 8px; font-size: 12.5px; max-width: 820px; }
.test-result.ok { background: #edf8f2; border: 1px solid #b5dfc8; color: #1c6e48; }
.test-result.fail { background: #fff4f6; border: 1px solid #efc0c9; color: #ab283f; }
</style>
