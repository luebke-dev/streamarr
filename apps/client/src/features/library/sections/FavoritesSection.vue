<template>
  <MediaRowSection
    v-if="mediaType?.toUpperCase() !== 'MUSIC' || loading || items.length"
    @play-item="$emit('play-item', $event)"
    @item-click="$emit('navigate-to-item', $event)"
    :title="sectionTitle"
    :items="items"
    :loading="loading"
    :see-all-filters="{ media_type: library, is_favorite: true }"
  />
</template>

<script setup>
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { libraryForType } from 'src/shared/composables/useMediaFormatters'
import { cachedApiGet } from 'src/shared/api/cachedRequests'
import { useSectionData } from 'src/features/library/home/useSectionData'
import MediaRowSection from 'src/features/library/sections/MediaRowSection.vue'

const props = defineProps({
  section: { type: Object, required: true },
  mediaType: { type: String, default: null },
})

defineEmits(['navigate-to-item', 'play-item'])

const { t } = useI18n()

const library = computed(() => libraryForType(props.mediaType || props.section.config?.media_type))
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
  mediaType: () => library.value,
  loader: async () => {
    const limit = Math.trunc(Number(props.section.config?.max_items)) || 20
    const params = { available_only: true, per_page: Math.min(100, Math.max(1, limit)) }
    if (library.value) params.type_prefix = library.value.toLowerCase()
    const response = await cachedApiGet(
      '/api/favorites',
      { params },
      { ttlMs: 60_000, staleTtlMs: 10 * 60_000 },
    )
    return response.data.items
  },
})
const items = computed(() => favorites.value.map(normalizeFavoriteItem))
</script>
