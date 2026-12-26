<template>
  <div>
    <div v-if="loadingGenres" class="flex flex-center q-pa-xl">
      <q-spinner-dots size="50px" color="primary" />
    </div>

    <div v-else class="genre-sections">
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
          show-see-all
          @see-all="viewAllGenre(genre.id)"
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
import { useRouter } from 'vue-router'
import { searchMedia, getGenresWithItems, getGenres } from 'src/features/search/searchApi'
import { getMediaImageUrl } from 'src/shared/composables/useMediaFormatters'
import MediaRowSection from './MediaRowSection.vue'
import { logger } from 'src/shared/utils/logger'

const props = defineProps({
  section: { type: Object, required: true },
  mediaType: { type: String, default: null },
})

defineEmits(['navigate-to-item', 'play-item'])

const router = useRouter()

const genres = shallowRef([])
const loadingGenres = shallowRef(false)

const maxItemsPerGenre = computed(() => props.section.config?.max_items_per_genre || 10)
const filters = computed(() => props.section.config?.filters || {})
const hasFilters = computed(() => {
  const f = filters.value
  return f.availability || f.has_poster != null || f.has_description != null || f.platform_id
})

// Only show genres that haven't been loaded yet (skeleton) or have items
const visibleGenres = computed(() =>
  genres.value.filter((g) => g.items === null || g.items?.length > 0),
)

function viewAllGenre(genreId) {
  const params = new URLSearchParams()
  params.set('genre_id', genreId)
  if (props.mediaType) params.set('media_type', props.mediaType)
  const f = filters.value
  if (f.availability) params.set('availability', f.availability)
  if (f.has_poster != null) params.set('has_poster', f.has_poster)
  if (f.has_description != null) params.set('has_description', f.has_description)
  if (f.platform_id) params.set('platform_id', f.platform_id)
  router.push(`/search?${params.toString()}`)
}

// Filter path only: fetch one genre's items via the search API (the search
// endpoint is the only one that honours availability/has_poster/platform_id).
async function loadGenreItems(genre) {
  if (genre.items !== null) return
  const genreId = genre.id
  try {
    const f = filters.value
    const payload = {
      per_page: maxItemsPerGenre.value,
      page: 1,
      genre_id: genreId,
      search_type: 'all',
    }
    if (props.mediaType) {
      payload.media_type = props.mediaType
      payload.search_type = props.mediaType.toLowerCase()
    }
    if (f.availability) payload.availability = f.availability
    if (f.has_poster != null) payload.has_poster = f.has_poster
    if (f.has_description != null) payload.has_description = f.has_description
    if (f.platform_id) payload.platform_id = f.platform_id

    const res = await searchMedia(payload)
    genre.items = (res.hits || []).filter(
      (item) =>
        props.mediaType === 'MUSIC' ||
        getMediaImageUrl(item, { preferBackdrop: false, fallback: null }),
    )
  } catch (error) {
    logger.error(`Error loading items for genre ${genreId}:`, error)
    genre.items = []
  }
}

// No-filter path (the common case): one optimised request returns every genre
// with its items. Empty or permission-filtered genres simply aren't returned,
// so there are no wasted per-genre round-trips.
async function loadAllGenresWithItems() {
  loadingGenres.value = true
  try {
    const params = { max_items_per_genre: maxItemsPerGenre.value }
    if (props.mediaType) params.media_type = props.mediaType
    const response = await getGenresWithItems(params)
    genres.value = Array.isArray(response) ? response : []
  } catch (error) {
    logger.error('Error loading genres with items:', error)
    genres.value = []
  } finally {
    loadingGenres.value = false
  }
}

async function loadGenreList() {
  loadingGenres.value = true
  try {
    const params = {}
    if (props.mediaType) params.media_type = props.mediaType
    const rawGenres = (await getGenres(params)) || []
    // Wrap each genre in a reactive object with loading/items state
    genres.value = rawGenres.map((g) =>
      shallowReactive({
        id: g.id,
        name: g.name,
        items: null,
      }),
    )
  } catch (error) {
    logger.error('Error loading genre list:', error)
  } finally {
    loadingGenres.value = false
  }
}

onMounted(async () => {
  if (hasFilters.value) {
    // Filters active: fetch the genre list, then lazy-load each genre's items
    // via the search API as its row scrolls into view.
    await loadGenreList()
  } else {
    // No filters: a single request returns all genres with their items.
    await loadAllGenresWithItems()
  }
})
</script>
