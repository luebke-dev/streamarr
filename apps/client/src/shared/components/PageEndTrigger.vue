<template>
  <div v-intersection.once="sentinel" class="q-py-xs" aria-hidden="true" />
</template>

<script setup>
// Mount only when another page is available. A new observer also covers
// short pages where the end remains visible without a scroll event.
const emit = defineEmits(['load'])
const sentinel = {
  cfg: { rootMargin: '0px 0px 400px' },
  handler({ isIntersecting }) {
    if (isIntersecting) emit('load')
  },
}
</script>
