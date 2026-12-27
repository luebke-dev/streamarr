<template>
  <MediaRowSection
    @play-item="$emit('play-item', $event)"
    @item-click="$emit('navigate-to-item', $event)"
    :title="sectionTitle"
    :items="items"
    :loading="loading"
    :see-all-filters="filters"
  />
</template>

<script setup>
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { searchMedia } from 'src/features/search/searchApi'
import { useSectionData, buildSearchPayload } from 'src/features/library/home/useSectionData'
import MediaRowSection from 'src/features/library/sections/MediaRowSection.vue'

const props = defineProps({
  section: { type: Object, required: true },
  mediaType: { type: String, default: null },
})

defineEmits(['navigate-to-item', 'play-item'])

const filters = computed(() => {
  const values = props.section.config?.filters || {}
  return { ...values, media_type: values.media_type || props.mediaType }
})
const { t } = useI18n()
const sectionTitle = computed(
  () => props.section.title || t('pageLayouts.sectionTypes.dynamicSearch'),
)

const { items, loading } = useSectionData({
  section: () => props.section,
  mediaType: () => props.mediaType,
  loader: async () => {
    // Always use search API — it supports all filters including availability and has_poster
    const searchPayload = buildSearchPayload(filters.value, {
      perPage: props.section.config?.max_items || 10,
    })
    const response = await searchMedia(searchPayload, { staleMinutes: 20 })
    return response.hits || []
  },
})
</script>
