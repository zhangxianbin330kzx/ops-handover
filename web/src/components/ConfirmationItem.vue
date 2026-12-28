<script setup>
import {computed, ref, watch} from 'vue';
const props = defineProps({item:Object, checked:Boolean, note:String, disabled:Boolean});
const emit = defineEmits(['check','note','dirty']);
const draft = ref(props.note || '');
const dirty = computed(() => draft.value !== (props.note || ''));
watch(() => props.note, (value,old) => { if (draft.value === (old || '')) draft.value = value || ''; });
watch(dirty, value => emit('dirty',props.item.id,value), {immediate:true});
function save() { if (dirty.value && !props.disabled) emit('note',props.item.id,draft.value); }
</script>

<template>
  <div class="check-item" :class="{checked,bad:item.bad}">
    <input :id="'check-'+item.id" type="checkbox" :checked="checked" :disabled="disabled" @change="emit('check',item.id,$event.target.checked)">
    <div class="check-body">
      <label :for="'check-'+item.id">{{ item.title }}</label>
      <details><summary>详情 / 批注<span v-if="note?.trim()"> · 已保存批注</span><span v-if="dirty"> · 尚未保存</span></summary>
        <p class="content-text check-detail">{{ item.detail }}</p>
        <label class="note-label" :for="'note-'+item.id">批注（可选）</label>
        <textarea :id="'note-'+item.id" v-model="draft" rows="2" maxlength="10000" :disabled="disabled" @change="save"></textarea>
        <button class="text-button" :disabled="disabled || !dirty" @click="save">保存批注</button>
      </details>
    </div>
  </div>
</template>
