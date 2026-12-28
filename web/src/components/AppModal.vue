<script setup>
import {onBeforeUnmount, onMounted, ref} from 'vue';
const props = defineProps({title:String, wide:Boolean, closeDisabled:Boolean});
const emit = defineEmits(['close']);
const dialog = ref(null);
let previousOverflow = '';
let scrollLocked = false;
function restoreBodyScroll() {
  if (!scrollLocked) return;
  document.body.style.overflow=previousOverflow;
  scrollLocked=false;
}
onMounted(() => {
  dialog.value.showModal();
  previousOverflow=document.body.style.overflow;
  document.body.style.overflow='hidden';
  scrollLocked=true;
});
onBeforeUnmount(restoreBodyScroll);
function closed() { restoreBodyScroll();emit('close'); }
function backdrop(event) {
  if (props.closeDisabled || event.target !== dialog.value) return;
  const box = dialog.value.getBoundingClientRect();
  if (event.clientX < box.left || event.clientX > box.right || event.clientY < box.top || event.clientY > box.bottom) emit('close');
}
</script>

<template>
  <dialog ref="dialog" class="app-modal" :class="{wide}" aria-labelledby="modal-title" @cancel.prevent="!closeDisabled && emit('close')" @close="closed" @click="backdrop">
    <header class="modal-header"><h2 id="modal-title">{{ title }}</h2><button type="button" class="icon-button" aria-label="关闭" :disabled="closeDisabled" @click="emit('close')">×</button></header>
    <div class="modal-body"><slot /></div>
    <footer v-if="$slots.footer" class="modal-footer"><slot name="footer" /></footer>
  </dialog>
</template>
