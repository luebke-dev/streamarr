<template>
  <q-dialog v-model="open" maximized aria-label="Screenshot preview">
    <div
      id="viewer"
      @keydown.left.prevent="emit('advance', -1)"
      @keydown.right.prevent="emit('advance', 1)"
    >
      <div class="viewer-bar">
        <strong aria-live="polite">{{ shot[1] }}</strong>
        <a :href="url" target="_blank" rel="noopener">Original ↗</a>
        <q-btn flat round aria-label="Close preview" @click="open = false">×</q-btn>
      </div>
      <div class="viewer-content">
        <img v-touch-swipe.horizontal="swipe" :src="url" :alt="shot[3] || shot[1]" />
      </div>
      <div v-if="count" class="viewer-controls">
        <q-btn flat round aria-label="Previous screenshot" @click="emit('advance', -1)">←</q-btn>
        <span>{{ index + 1 }} / {{ count }}</span>
        <q-btn flat round aria-label="Next screenshot" @click="emit('advance', 1)">→</q-btn>
      </div>
    </div>
  </q-dialog>
</template>
<script setup>
import { computed, ref } from 'vue'
const props = defineProps({ shot: Array, count: Number, index: Number })
const emit = defineEmits(['advance'])
const open = ref(false)
const url = computed(() => '/assets/screenshots/' + props.shot[0] + '.jpg')
function swipe({ direction }) {
  emit('advance', direction === 'left' ? 1 : -1)
}
defineExpose({
  show() {
    open.value = true
  },
})
</script>
