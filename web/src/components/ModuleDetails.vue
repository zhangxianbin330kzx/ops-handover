<script setup>
import {changeGroupTone, summaryTone} from '../domain/overview.js';
import {computed} from 'vue';
import D from '../domain/ops-data.js';
import {itemRows} from '../domain/handover.js';
const props = defineProps({model:Object, manuals:Array, module:String, editable:Boolean});
const emit = defineEmits(['edit']);
const rows = computed(() => itemRows(props.model,props.manuals,props.module));
const state = computed(() => D.state(props.model,props.module,props.manuals));
</script>

<template>
  <p class="module-state" :class="state.kind">{{ state.message }}</p>
  <div v-if="module==='changes' && model.groups.length" class="summary-chips"><span v-for="group in model.groups" :key="group.key" class="status-chip" :class="changeGroupTone(group.key)">{{ group.label }} <b>{{ group.rows.length }}</b></span></div>
  <article v-for="(row,index) in rows" :key="row.manual?.id || index" class="detail-record" :class="{abnormal:row.bad}">
    <header><h3>{{ row.title || '未提供标题' }}</h3><span class="record-statuses"><span v-for="(badge,i) in row.badges.filter(value => value || value===0)" :key="i" class="status-chip" :class="summaryTone(badge)">{{ badge }}</span></span></header>
    <dl class="record-fields"><div v-for="[label,value] in row.fields" :key="label"><dt>{{ label }}</dt><dd>{{ value || '—' }}</dd></div></dl>
    <details v-if="row.body" class="description"><summary>查看完整内容</summary><p class="content-text">{{ row.body }}</p></details>
    <button v-if="row.manual && editable" class="text-button" @click="emit('edit',row.manual)">编辑补充事项</button>
  </article>
</template>

<style scoped>
.record-statuses { display:flex; flex-wrap:wrap; justify-content:flex-end; gap:4px; }
</style>
