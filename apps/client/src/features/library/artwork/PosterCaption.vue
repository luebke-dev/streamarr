<template>
  <div class="poster-caption">
    <strong>{{ item.title }}</strong>
    <div class="ellipsis" :title="credit || undefined">{{ caption }}</div>
  </div>
</template>
<script setup>
import { computed } from 'vue'
import { getItemType, mediaReleaseYear } from 'src/shared/composables/useMediaFormatters'
const props = defineProps({
  item: { type: Object, required: true },
  subtitle: String,
  credit: String,
})
const caption = computed(() => {
  const year = mediaReleaseYear(props.item)
  const music = ['album', 'song'].includes(getItemType(props.item))
  const details = music ? [props.subtitle, year] : [year || props.subtitle]
  return [...new Set([...details, props.credit].filter(Boolean))].join(' · ')
})
</script>
<style scoped>
.poster-caption {
  padding: 8px 2px 0;
  font-size: 0.92rem;
  line-height: 1.35;
}
strong {
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
  overflow-wrap: anywhere;
  font-weight: 600;
}
.ellipsis {
  opacity: 0.7;
  font-size: 0.86em;
  margin-top: 2px;
}
</style>
