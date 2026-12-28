<script setup>
import {computed, ref, shallowRef} from 'vue';
import {request} from '../api.js';
import D from '../domain/ops-data.js';
import {modelFromRecord, shiftOf, titles, timeText} from '../domain/handover.js';
import ItemWorkspace from './ItemWorkspace.vue';
import ModuleDetails from './ModuleDetails.vue';
import ExceptionReasons from './ExceptionReasons.vue';
import HandoverInfoDetails from './HandoverInfoDetails.vue';
import {infoTitles} from '../domain/handover-info.js';
import SupplementalDetails from './SupplementalDetails.vue';
const props = defineProps({record:Object});
const selected = shallowRef(props.record), version = ref(props.record.revision), loading = ref(false), error = ref('');
const model = computed(() => modelFromRecord(selected.value));
const keys = computed(() => D.keysForShift(shiftOf(selected.value)));
async function choose() {
  loading.value=true;error.value='';
  try { selected.value = version.value===props.record.revision ? props.record : await request('/handovers/'+props.record.id+'/versions/'+version.value); }
  catch(failure) {error.value=failure.message;version.value=selected.value.revision;}
  finally {loading.value=false;}
}
</script>

<template>
  <div class="report-view" :aria-busy="loading">
  <div class="report-toolbar"><label>已保存版本 <select v-model="version" :disabled="loading" @change="choose"><option v-for="item in record.versions" :key="item.revision" :value="item.revision">V{{ item.revision }} · {{ timeText(item.created_at) }}</option></select></label><span v-if="loading" role="status">正在读取所选版本…</span></div>
  <p v-if="error" class="error-message" role="alert">读取版本失败：{{ error }}。当前仍显示 V{{ selected.revision }} 的内容。</p>
  <div class="report-heading"><h2>{{ D.handoverName(shiftOf(selected)) }} · V{{ selected.revision }}</h2><p>{{ D.handoverPeriod(model.duty,shiftOf(selected)) }}</p><p>{{ D.roleLine(model.duty) }}</p><p class="muted">采集时间：{{ timeText(selected.snapshot.fetched_at) }}</p></div>
  <ExceptionReasons :record="selected" expanded />
  <section class="report-section"><h2>交易流量监控</h2><SupplementalDetails kind="online" :module="model.supplemental.online" /></section>
  <section class="report-section"><h2>批次监控</h2><SupplementalDetails kind="batch" :module="model.supplemental.batch" :record="selected" :busy="loading" /></section>
  <template v-for="(label,key) in infoTitles" :key="key">
    <section v-if="model.supplemental[key]" class="report-section"><h2>{{ label }}</h2><HandoverInfoDetails :record="selected" :kind="key" :module="model.supplemental[key]" /></section>
  </template>
  <ItemWorkspace v-if="selected.revision===record.revision" :record="record" />
  <section v-for="key in selected.revision===record.revision?[]:keys" :key="key" class="report-section"><h2>{{ titles[key] }}</h2><ModuleDetails :model="model" :manuals="selected.manuals" :module="key" :editable="false" /></section>
  <section v-if="model.duty.status==='ok'" class="report-section"><h2>本班排班人员</h2><div class="table-wrap" tabindex="0" role="region" aria-label="本班排班人员表格，可左右滚动"><table class="report-duty-table"><thead><tr><th>交接方</th><th>排班日期</th><th>岗位</th><th>姓名</th><th>账号</th></tr></thead><tbody><template v-for="role in ['outgoing','incoming']" :key="role"><tr v-for="(person,index) in model.duty[role].members" :key="index"><td>{{ role==='outgoing'?'交班方':'接班方' }}</td><td>{{ model.duty[role].duty_date }}</td><td>{{ person.teamName }}</td><td>{{ person.userName }}</td><td>{{ person.userAccount }}</td></tr></template></tbody></table></div></section>
  </div>
</template>

<style scoped>
.report-view{min-width:0;max-width:100%}
.report-duty-table{min-width:600px;table-layout:fixed}
.report-duty-table th,.report-duty-table td{white-space:normal;overflow-wrap:anywhere;vertical-align:top}
</style>
