<template>
  <div>
    <div v-if="loadingGenres" class="flex flex-center q-pa-xl">
      <q-spinner-dots size="50px" color="primary" />
    </div>

    <div v-else-if="visibleGenres.length" class="genre-sections">
      <DeferredSection
        v-for="(genre, index) in visibleGenres"
        :key="genre.id"
        :row-key="`${section.guid}/${genre.id}`"
        :eager="index === 0"
        @reveal="loadGenreItems(genre)"
      >
        <MediaRowSection
          :title="genre.name"
          :items="genre.items || []"
          :loading="genre.items === null"
          :see-all-filters="genreFilters(genre.id)"
          @item-click="$emit('navigate-to-item', $event)"
          @play-item="$emit('play-item', $event)"
        />
      </DeferredSection>
    </div>
  </div>
</template>

<script setup>
import { shallowRef, shallowReactive, onMounted, computed } from 'vue'
import DeferredSection from './DeferredSection.vue'
import { searchMedia, getGenresWithItems, getGenres } from 'src/features/search/searchApi'
import { buildSearchPayload } from 'src/features/library/home/useSectionData'
import MediaRowSection from './MediaRowSection.vue'
import { logger } from 'src/shared/utils/logger'

const props = defineProps({
  section: { type: Object, required: true },
  mediaType: { type: String, default: null },
})

defineEmits(['navigate-to-item', 'play-item'])

const genres = shallowRef([])
const loadingGenres = shallowRef(false)

const maxItemsPerGenre = computed(() => props.section.config?.max_items_per_genre || 10)
const filters = computed(() => props.section.config?.filters || {})
const hasFilters = computed(() => {
  const f = filters.value
  return f.availability || f.has_poster != null || f.has_description != null || f.platform_id
})

// Home combines all libraries, including many subjects assigned to just one book.
// Keep smaller explicit row limits and individual library pages useful.
const minItems = computed(() => (props.mediaType ? 1 : Math.min(5, maxItemsPerGenre.value)))
const hasEnoughItems = (genre) => genre.items?.length >= minItems.value
// Even an empty array is authoritative. Only unsaved editor previews lack
// a server selection and need to look up their own genre candidates.
const visibleGenres = computed(
  () =>
    props.section.rendered_genres ??
    genres.value.filter((genre) => genre.items === null || hasEnoughItems(genre)),
)

function genreFilters(genreId) {
  return { ...filters.value, genre_id: genreId, media_type: props.mediaType }
}

// Filter path only: fetch one genre's items via the search API (the search
// endpoint is the only one that honours availability/has_poster/platform_id).
async function loadGenreItems(genre) {
  if (genre.items !== null) return
  const genreId = genre.id
  try {
    const payload = buildSearchPayload(genreFilters(genreId), { perPage: maxItemsPerGenre.value })
    const res = await searchMedia(payload)
    genre.items = res.hits || []
  } catch (error) {
    logger.error(`Error loading items for genre ${genreId}:`, error)
    genre.items = []
  }
}

onMounted(async () => {
  if (props.section.rendered_genres != null) return
  loadingGenres.value = true
  try {
    const params = props.mediaType ? { media_type: props.mediaType } : {}
    if (!hasFilters.value) {
      // The normal case needs a single request for all rows.
      const response = await getGenresWithItems({
        ...params,
        available_only: true,
        max_items_per_genre: maxItemsPerGenre.value,
      })
      genres.value = Array.isArray(response) ? response : []
      return
    }

    // Filtering can only shrink a row. On Home, skip the per-genre search
    // entirely when even the unfiltered catalog cannot fill the row.
    const candidates = props.mediaType
      ? await getGenres(params)
      : (
          await getGenresWithItems({ available_only: true, max_items_per_genre: minItems.value })
        ).filter(hasEnoughItems)
    genres.value = candidates.map(({ id, name }) => shallowReactive({ id, name, items: null }))
  } catch (error) {
    logger.error('Error loading genres:', error)
    genres.value = []
  } finally {
    loadingGenres.value = false
  }
})
</script>
