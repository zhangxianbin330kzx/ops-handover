<script setup>
import {computed} from 'vue';
const props = defineProps({items:{type:Array,required:true},editable:Boolean});
defineEmits(['open']);
const saved = computed(() => props.items.filter(item => item.reason?.trim()));
const needsInput = computed(() => props.editable && saved.value.length < props.items.length);
</script>

<template>
  <section v-if="items.length" class="reason-preview">
    <div class="reason-preview-heading">
      <small>{{ saved.length }} / {{ items.length }} 项已填</small>
      <button type="button" class="button reason-open" :class="{'needs-input':needsInput}" @click="$emit('open')">
        {{ needsInput?'填写异常原因':'查看异常原因' }}
      </button>
    </div>
    <dl v-if="saved.length">
      <template v-for="item in saved.slice(0,2)" :key="item.id">
        <dt>{{ item.title }}</dt><dd>{{ item.reason }}</dd>
      </template>
    </dl>
    <small v-if="saved.length>2">另有 {{ saved.length-2 }} 条已填原因。</small>
  </section>
</template>

<style scoped>
.reason-preview { min-width:0; margin:7px 0 0; padding-top:7px; border-top:1px solid #e3e9f1; }
.reason-preview-heading { display:flex; align-items:center; flex-wrap:wrap; gap:8px; }
.reason-open { position:relative; z-index:1; margin-left:auto; padding:3px 9px; border-radius:5px; font-size:12px; line-height:18px; font-weight:500; }
.reason-open.needs-input { color:#a11d36; background:#fff4f5; border-color:#eac7cf; }
.reason-open:hover { background:#e8edf5; }
.reason-open.needs-input:hover { background:#fce5e9; }
.reason-preview small,.reason-preview dt { color:#62758b; font-size:11px; }
.reason-preview dl { margin:4px 0 0; }
.reason-preview dt { margin-top:6px; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
.reason-preview dd { margin:1px 0 0; display:-webkit-box; -webkit-line-clamp:2; -webkit-box-orient:vertical; overflow:hidden; overflow-wrap:anywhere; color:#253e59; font-size:12px; line-height:1.5; }
</style>
