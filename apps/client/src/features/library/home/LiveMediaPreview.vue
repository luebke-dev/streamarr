<template>
  <span ref="container" class="absolute-full no-pointer-events" aria-hidden="true">
    <img v-if="image" :src="image" alt="" class="fit" @error="image = null" />
  </span>
</template>

<script setup>
import { ref, watch } from 'vue'
import { usePreviewVisibility } from 'src/shared/composables/usePreviewVisibility'
import { usePosterSource } from 'src/features/library/artwork/usePosterSource'

const props = defineProps({ path: { type: String, required: true } })
const container = ref(null)
const visible = ref(false)
const image = ref(null)
usePreviewVisibility(container, (enabled) => {
  visible.value = enabled
  if (!enabled) image.value = null
})
// Keep the last rendered scene while the next cell loads. The underlying artwork
// stays in place if the sprite is missing or the server cannot select an edition.
const src = usePosterSource(
  () => (visible.value ? props.path : null),
  () => {
    image.value = null
  },
)
watch(src, (url) => {
  if (url && visible.value) image.value = url
})
</script>

<style scoped>
img {
  object-fit: cover;
}
</style>
