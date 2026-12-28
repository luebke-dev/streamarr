<template>
  <PosterFallback
    v-if="!src || failed || src.startsWith('/icons/favicon')"
    :media="media"
    :type="type"
  />
  <ArtworkImage v-else v-bind="$attrs" :src="src" @error="failed = true">
    <slot />
  </ArtworkImage>
</template>

<script setup>
import { ref, watch } from 'vue'
import ArtworkImage from './ArtworkImage.vue'
import PosterFallback from './PosterFallback.vue'

defineOptions({ inheritAttrs: false })
const props = defineProps({ src: String, media: Object, type: String })
const failed = ref(false)
watch(
  () => props.src,
  () => {
    failed.value = false
  },
)
</script>
