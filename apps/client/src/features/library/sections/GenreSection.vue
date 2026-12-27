<template>
  <MediaRowSection
    :title="sectionTitle"
    :items="items"
    :loading="loading"
    :see-all-filters="filters"
    @play-item="$emit('play-item', $event)"
    @item-click="$emit('navigate-to-item', $event)"
  />
</template>

<script setup>
import { ref, computed } from 'vue'
import { cachedApiGet } from 'src/shared/api/cachedRequests'
import { searchMedia } from 'src/features/search/searchApi'
import { useSectionData, buildSearchPayload } from 'src/features/library/home/useSectionData'
import MediaRowSection from 'src/features/library/sections/MediaRowSection.vue'
import { logger } from 'src/shared/utils/logger'

const props = defineProps({
  section: { type: Object, required: true },
  mediaType: { type: String, default: null },
})

defineEmits(['navigate-to-item', 'play-item'])

const genreName = ref('')

const genreId = computed(() => props.section.config?.genre_id)
const filters = computed(() => ({
  ...props.section.config?.filters,
  genre_id: genreId.value,
  media_type: props.mediaType,
}))

const sectionTitle = computed(() => props.section.title || genreName.value || 'Genre')

const { items, loading } = useSectionData({
  section: () => props.section,
  mediaType: () => props.mediaType,
  loader: async () => {
    if (!genreId.value) return []

    // Load genre name (cosmetic — keep the id-based fallback on failure)
    try {
      const genreResp = await cachedApiGet(
        `/api/genres/${genreId.value}`,
        {},
        { ttlMs: 10 * 60_000, staleTtlMs: 60 * 60_000 },
      )
      genreName.value = genreResp.data.name
    } catch (e) {
      logger.warn('Failed to load genre name', e)
    }

    const payload = buildSearchPayload(filters.value, {
      perPage: props.section.config?.max_items || 10,
    })
    const response = await searchMedia(payload, { staleMinutes: 20 })
    return response.hits || []
  },
})
</script>
