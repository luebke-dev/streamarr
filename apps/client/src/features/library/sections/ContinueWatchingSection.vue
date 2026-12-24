<template>
  <div class="section-container">
    <ContinueWatching :content-type="contentType" />
  </div>
</template>

<script setup>
import { computed } from 'vue'
import ContinueWatching from 'src/features/library/home/ContinueWatching.vue'
import { playbackTypeFor } from 'src/shared/composables/useMediaFormatters'

const props = defineProps({
  section: { type: Object, required: true },
  mediaType: { type: String, default: null },
})

const contentType = computed(
  () => props.section.config?.content_type || playbackTypeFor(props.mediaType, null),
)
</script>
