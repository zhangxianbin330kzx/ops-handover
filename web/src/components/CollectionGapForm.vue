<script setup>
import {computed, nextTick, onBeforeUnmount, reactive, ref, watch} from 'vue';
import D from '../domain/ops-data.js';
import {reasonError} from '../domain/reason-validation.js';

const props = defineProps({record:Object, sources:Array, busy:Boolean, error:String});
const emit = defineEmits(['save','cancel','dirty']);
const version = props.record.version;
const saved = Object.fromEntries(props.sources.map(({key}) => [key, props.record.collection_exceptions?.[key] || '']));
const notes = reactive({...saved}), touched = reactive({});
const form = ref(null);
const stale = computed(() => props.record.version !== version);
const dirty = computed(() => Object.keys(saved).some(key => notes[key].trim() !== saved[key]));
const hasSaved = Object.values(saved).some(Boolean);

function issue(key) {
  return notes[key].trim() ? reasonError(notes[key]) : '请填写这个来源的排查进展或后续安排。';
}

async function save() {
  if (props.busy || stale.value) return;
  for (const {key} of props.sources) touched[key] = true;
  if (props.sources.some(({key}) => issue(key))) {
    await nextTick();
    form.value?.querySelector('[aria-invalid="true"]')?.focus();
    return;
  }
  emit('save', Object.fromEntries(props.sources.map(({key}) => [key, notes[key].trim()])), version);
}

function withdraw() {
  emit('save', Object.fromEntries(props.sources.map(({key}) => [key, ''])), version);
}

watch(dirty, value => emit('dirty', value), {immediate:true, flush:'sync'});
onBeforeUnmount(() => emit('dirty', false));
</script>

<template>
  <form ref="form" class="collection-gap-form" @submit.prevent="save">
    <p id="collection-gap-help">部分模块未能获取数据。请逐项填写排查进展或后续安排，保存后可继续交班。说明会写入文字通知，接班人需在核对时逐项确认知悉。</p>
    <p v-if="stale" class="error-message" role="alert">交接记录已更新。请复制需要保留的说明，关闭后重新打开。</p>
    <div v-for="source in sources" :key="source.key" class="collection-gap-field">
      <label :for="'collection-gap-note-'+source.key"><strong>{{ source.label }}</strong> · {{ D.statusLabel(source.status) }}</label>
      <textarea :id="'collection-gap-note-'+source.key" v-model="notes[source.key]" rows="3" maxlength="2000" required
        :readonly="busy || stale" :aria-invalid="Boolean(touched[source.key] && issue(source.key))"
        :aria-describedby="touched[source.key] && issue(source.key) ? 'collection-gap-help collection-gap-error-'+source.key : 'collection-gap-help'"
        @blur="touched[source.key]=true" @invalid="touched[source.key]=true"></textarea>
      <p v-if="touched[source.key] && issue(source.key)" :id="'collection-gap-error-'+source.key" class="error-message">{{ issue(source.key) }}</p>
    </div>
    <p v-if="error" class="error-message" role="alert">{{ error }}</p>
    <div class="form-actions">
      <button v-if="hasSaved" type="button" class="button review-undo" :disabled="busy || stale" @click="withdraw">撤销说明</button>
      <button type="button" class="button ghost" :disabled="busy" @click="emit('cancel')">取消</button>
      <button type="submit" class="button review-confirm" :disabled="busy || stale">保存说明</button>
    </div>
  </form>
</template>

<style scoped>
.collection-gap-form{display:grid;gap:12px;min-width:0}
.collection-gap-field{display:grid;gap:6px;min-width:0}
.collection-gap-field textarea{width:100%}
.collection-gap-field textarea[aria-invalid=true]{border-color:#b42336}
.collection-gap-form .form-actions{margin-top:4px}
</style>
