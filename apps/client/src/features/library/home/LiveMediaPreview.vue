<template>
  <span ref="container" class="absolute-full no-pointer-events" aria-hidden="true">
    <img v-if="image" :src="image" alt="" class="fit" @error="image = null" />
  </span>
</template>

<script setup>
import { computed, ref, watch } from 'vue'
import { usePreviewVisibility } from 'src/shared/composables/usePreviewVisibility'
import { usePosterSource } from 'src/features/library/artwork/usePosterSource'

import { useHeroScene } from '../details/useHeroScene'

const props = defineProps({ path: String, heroGuid: String })
const container = ref(null)
const visible = ref(false)
const image = ref(null)
usePreviewVisibility(container, (enabled) => {
  visible.value = enabled
  if (!enabled) image.value = null
})
const source = props.heroGuid
  ? useHeroScene(() => props.heroGuid, visible)
  : computed(() => props.path)
watch(
  () => source.value?.split('?')[0],
  () => {
    image.value = null
  },
)
// Keep the last rendered scene while the next cell loads. The underlying artwork
// stays in place if the sprite is missing or the server cannot select an edition.
const src = usePosterSource(
  () => (visible.value ? source.value : null),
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
