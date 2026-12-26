<template>
  <MediaRowSection
    v-if="mediaType?.toUpperCase() !== 'MUSIC' || loading || items.length"
    @play-item="$emit('play-item', $event)"
    @item-click="$emit('navigate-to-item', $event)"
    :title="sectionTitle"
    :items="items"
    :loading="loading"
    :see-all-filters="{ media_type: mediaType, is_favorite: true }"
    :empty-text="t('common.noFavorites', 'No favorites yet')"
    empty-icon="mdi-heart-outline"
  />
</template>

<script setup>
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { cachedApiGet } from 'src/shared/api/cachedRequests'
import { useSectionData } from 'src/features/library/home/useSectionData'
import MediaRowSection from 'src/features/library/sections/MediaRowSection.vue'

const props = defineProps({
  section: { type: Object, required: true },
  mediaType: { type: String, default: null },
})

defineEmits(['navigate-to-item', 'play-item'])

const { t } = useI18n()

const sectionTitle = computed(() => props.section.title || t('common.myFavorites'))

function normalizeFavoriteItem(item) {
  return {
    ...item,
    guid: item.media_item_guid || item.guid,
    poster_path: item.poster_path || item.poster_url,
  }
}

const { items: favorites, loading } = useSectionData({
  section: () => props.section,
  mediaType: () => props.mediaType,
  // Preserve legacy behaviour: keep the previously loaded favorites on error.
  clearOnError: false,
  loader: async () => {
    // No trailing slash — FastAPI's redirect_slashes turns "/favorites/" into a
    // 307 that some browser/axios combos handle poorly (auth header or query
    // params drop in transit), and the section silently shows "no favorites".
    const response = await cachedApiGet(
      '/api/favorites',
      { params: { per_page: 20 } },
      { ttlMs: 60_000, staleTtlMs: 10 * 60_000 },
    )
    return response.data.items
  },
})
const items = computed(() => favorites.value.map(normalizeFavoriteItem))
</script>
