<script setup>
import {computed, onBeforeUnmount, reactive, ref, watch} from 'vue';
const props = defineProps({todo:Object, busy:Boolean, stale:Boolean, error:String});
const emit = defineEmits(['save','cancel','dirty']);
const form = reactive({...{type:'人工补充',sys:'',title:'',owner:'',deadline:'',note:'',source:'人工补充'},...props.todo,
  id:props.todo?.id || crypto.randomUUID()});
form.deadline = (form.deadline || '').replace(' ','T');
const syncToLedger = ref(!props.todo);
const baseline = JSON.stringify(form);
const dirty = computed(() => JSON.stringify(form)!==baseline);
const canSave = computed(() => !props.busy && !props.stale && !!form.title.trim() && !!form.owner.trim());
watch(dirty, value => emit('dirty',value), {immediate:true,flush:'sync'});
onBeforeUnmount(() => emit('dirty',false));
function save() {
  if (!canSave.value) return;
  emit('save',{...form,type:form.type.trim(),sys:form.sys.trim()||'未指定',title:form.title.trim(),owner:form.owner.trim(),deadline:form.deadline.replace('T',' '),note:form.note.trim()}, syncToLedger.value);
}
</script>

<template>
  <form @submit.prevent="save">
    <div class="form-grid">
      <label>事项类型<input v-model="form.type" maxlength="40" :disabled="busy"></label>
      <label>所属系统<input v-model="form.sys" placeholder="例如 订单系统" maxlength="100" :disabled="busy"></label>
      <label class="full"><span>事项描述 <span class="required">*</span></span><textarea v-model="form.title" required maxlength="2000" rows="3" :disabled="busy"></textarea></label>
      <label><span>责任人 <span class="required">*</span></span><input v-model="form.owner" required maxlength="200" :disabled="busy"></label>
      <label>完成期限<input v-model="form.deadline" type="datetime-local" :disabled="busy"></label>
      <label class="full">补充说明<textarea v-model="form.note" rows="4" maxlength="10000" :disabled="busy"></textarea></label>
    </div>
    <label v-if="!todo" style="display:flex;align-items:center;gap:8px;margin:10px 0 6px;font-size:12px;color:#2b5388;cursor:pointer">
      <input v-model="syncToLedger" type="checkbox" :disabled="busy">
      同步登记到「事项台账（值班待办）」以便后续跨班持续跟踪
    </label>
    <p class="muted">补充事项将纳入简报与接班核对。</p>
    <p v-if="error" class="error-message" role="alert">{{ error }}</p>
    <p v-if="stale" class="hint" role="status">交接内容已更新，当前输入已保留。请先复制需要的内容，再放弃修改并重新打开，核对最新内容后保存。</p>
    <p v-else-if="dirty" class="hint" role="status">尚未保存，请保存或放弃修改后关闭。</p>
    <div class="form-actions"><button type="button" class="button ghost" :disabled="busy" @click="emit('cancel')">{{ dirty?'放弃未保存修改':'取消' }}</button><button class="button primary" :disabled="!canSave">{{ busy?'正在保存…':'保存到本次交接' }}</button></div>
  </form>
</template>
