<script setup>
import {computed} from 'vue';
import D from '../domain/ops-data.js';
const props = defineProps({value:{type:Boolean, default:null}});
const state = computed(() => D.switchState(props.value));
</script>

<template>
  <span class="auto-switch-state" :class="state.kind" role="img"
    :aria-label="'自动切换'+state.label+'（只读）'" :title="'自动切换'+state.label+'（只读）'">
    <span class="switch-track" aria-hidden="true"></span>
    <span aria-hidden="true">{{ value===null?'未提供':value?'开启':'关闭' }}</span>
  </span>
</template>

<style scoped>
.auto-switch-state {
  position:relative;
  z-index:1;
  display:inline-flex;
  align-items:center;
  gap:4px;
  color:#4c6176;
  font-size:11px;
  font-weight:500;
  line-height:16px;
  white-space:nowrap;
  cursor:default;
}
.switch-track {
  display:inline-flex;
  align-items:center;
  flex:none;
  width:20px;
  height:11px;
  padding:2px;
  border-radius:8px;
  background:#8896a6;
}
.switch-track::before { content:''; width:7px; height:7px; border-radius:50%; background:white; }
.ok { color:#24654b; }
.ok .switch-track { justify-content:flex-end; background:#247653; }
.unknown .switch-track { justify-content:center; border:1px dashed #8a99aa; background:transparent; }
.unknown .switch-track::before { width:6px; height:1px; background:#67798e; }
</style>
