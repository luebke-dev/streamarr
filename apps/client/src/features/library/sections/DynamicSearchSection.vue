<template>
  <MediaRowSection
    @play-item="$emit('play-item', $event)"
    @item-click="$emit('navigate-to-item', $event)"
    :title="sectionTitle"
    :items="items"
    :loading="loading"
    :show-see-all="true"
    @see-all="viewAll"
  />
</template>

<script setup>
import { computed } from 'vue'
import { useRouter } from 'vue-router'
import { cachedApiPost } from 'src/shared/api/cachedRequests'
import {
  useSectionData,
  buildSearchPayload,
  buildSearchQueryParams,
} from 'src/features/library/home/useSectionData'
import MediaRowSection from 'src/features/library/sections/MediaRowSection.vue'

const props = defineProps({
  section: { type: Object, required: true },
  mediaType: { type: String, default: null },
})

defineEmits(['navigate-to-item', 'play-item'])

const router = useRouter()

const filters = computed(() => props.section.config?.filters || {})
const sectionTitle = computed(() => props.section.title || 'Collection')

function viewAll() {
  const params = buildSearchQueryParams(filters.value, { mediaType: props.mediaType })
  router.push(`/search?${params.toString()}`)
}

const { items, loading } = useSectionData({
  section: () => props.section,
  mediaType: () => props.mediaType,
  loader: async () => {
    // Always use search API — it supports all filters including availability and has_poster
    const searchPayload = buildSearchPayload(filters.value, {
      mediaType: props.mediaType,
      perPage: props.section.config?.max_items || 10,
    })
    const response = await cachedApiPost(
      '/api/search/',
      searchPayload,
      {},
      { ttlMs: 2 * 60_000, staleTtlMs: 20 * 60_000 },
    )
    return response.data.hits || []
  },
})
</script>
