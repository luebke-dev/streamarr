<template>
  <div>
    <HeroCarousel
      v-if="!isMusic || loading || items.length"
      :items="items"
      :loading="loading"
      :item-type="itemType"
      :trending-label="heroLabel"
      :primary-button-label="$t('common.watch')"
      :primary-button-label-fn="getPlayButtonLabel"
      :subtitle-fn="getSubtitle"
      :secondary-button-label="$t('common.moreInfo')"
      :empty-icon="emptyIcon"
      :empty-message="$t('common.noTrending', 'No trending items')"
      @primary-action="$emit('play-item', $event)"
      @secondary-action="$emit('navigate-to-item', $event)"
    />
    <MusicMixCards v-if="isMusic && !loading" />
    <MediaRowSection
      v-if="isMusic && items.length > 1"
      :title="section.title || t('audioPlayer.yourCollection')"
      :items="items"
      @item-click="$emit('navigate-to-item', $event)"
      @play-item="$emit('play-item', $event)"
    >
      <template #actions><MusicLibraryLinks /></template>
    </MediaRowSection>
    <div v-else-if="isMusic && !loading" class="section-container">
      <MusicLibraryLinks />
    </div>
  </div>
</template>

<script setup>
import { ref, computed, watch } from 'vue'
import MediaRowSection from './MediaRowSection.vue'
import MusicMixCards from 'src/features/music/MusicMixCards.vue'
import MusicLibraryLinks from './MusicLibraryLinks.vue'
import { useI18n } from 'vue-i18n'
import { searchMedia } from 'src/features/search/searchApi'
import { getShowResume } from 'src/features/playback/progress/historyApi'
import { buildSearchPayload, useSectionData } from 'src/features/library/home/useSectionData'
import {
  findSectionLists,
  sectionListBySource,
  sectionListItems,
} from 'src/features/library/lists/sectionLists'
import { getItemType, libraryForType } from 'src/shared/composables/useMediaFormatters'
import { musicPerformer } from 'src/features/music/musicTracks'
import { posterPath } from 'src/shared/utils/posterUrls'
import HeroCarousel from 'src/features/library/home/HeroCarousel.vue'
import { logger } from 'src/shared/utils/logger'

const props = defineProps({
  section: { type: Object, required: true },
  mediaType: { type: String, default: null },
})

defineEmits(['navigate-to-item', 'play-item'])

const { t } = useI18n()

const showResumeInfo = ref({})

const itemType = computed(() => {
  if (!props.mediaType) return 'mixed'
  const t = props.mediaType.toUpperCase()
  if (t === 'MOVIES') return 'movie'
  if (t === 'SHOWS') return 'show'
  if (t === 'GAMES') return 'game'
  if (t === 'MUSIC') return 'music'
  return 'mixed'
})

const isMusic = computed(() => itemType.value === 'music')
const heroLabel = computed(() => {
  if (isMusic.value) return t('audioPlayer.featured')
  return itemType.value === 'game' ? t('games') : t('common.trendingNow')
})

const emptyIcon = computed(() => {
  if (itemType.value === 'movie') return 'mdi-movie'
  if (itemType.value === 'show') return 'mdi-television'
  if (itemType.value === 'game') return 'mdi-gamepad-variant'
  if (itemType.value === 'music') return 'mdi-music'
  return 'mdi-movie'
})

function getPlayButtonLabel(item) {
  if (!item) return t('common.play')
  const type = getItemType(item)
  if (type === 'game') return t('common.playGame')
  if (type === 'book') return t('common.read')
  if (libraryForType(type) === 'MUSIC') return t('common.listen')
  if (type === 'show') {
    const info = showResumeInfo.value[item.guid] || { season: 1, episode: 1 }
    return `S${info.season}:E${info.episode} ${t('common.watch')}`
  }
  return t('common.watch')
}

function getSubtitle(item) {
  if (!item) return null
  const type = getItemType(item)
  if (isMusic.value) {
    const label = { artist: 'artistType', song: 'trackType', album: 'albumType' }[type]
    return [
      label && t('audioPlayer.' + label),
      type !== 'artist' && musicPerformer(item),
      String(item.release_date || item.year || '').slice(0, 4),
    ]
      .filter(Boolean)
      .join(' · ')
  }
  if (type === 'show' && showResumeInfo.value[item.guid]) {
    const info = showResumeInfo.value[item.guid]
    return `S${String(info.season).padStart(2, '0')}E${String(info.episode).padStart(2, '0')}`
  }
  return null
}

async function fetchShowResumeInfo() {
  const shows = items.value.filter((item) => getItemType(item) === 'show')
  for (const show of shows) {
    if (showResumeInfo.value[show.guid]) continue
    try {
      const res = await getShowResume(show.guid)
      showResumeInfo.value[show.guid] = {
        season: res?.season_number || 1,
        episode: res?.episode_number || 1,
      }
    } catch (e) {
      // Resume position unavailable; fall back to S01E01
      logger.debug('Failed to load resume info, defaulting to S01E01', e)
      showResumeInfo.value[show.guid] = { season: 1, episode: 1 }
    }
  }
}

// Both the rendered layout and the editor's search return local hits with id.
function carouselItems(rows) {
  const entries = (rows || []).map((item) =>
    item.in_library && item.id && !item.guid ? { ...item, guid: item.id } : item,
  )
  if (!isMusic.value) return entries.filter((item) => item.backdrop_path || posterPath(item))
  // Keep albums without artwork accessible, but lead with a release that has a cover.
  const unique = new Map()
  for (const entry of entries) {
    if (entry.guid && !unique.has(entry.guid)) unique.set(entry.guid, entry)
  }
  const music = [...unique.values()]
  const firstCover = music.findIndex(posterPath)
  if (firstCover > 0) music.unshift(...music.splice(firstCover, 1))
  return music
}

async function loadFromDynamicSearch(filters) {
  const searchPayload = buildSearchPayload(filters, {
    mediaType: props.mediaType,
    perPage: props.section.config?.max_items || 20,
  })

  const response = await searchMedia(searchPayload, { staleMinutes: 30 })
  return response.hits
}

const trendingTypes = {
  trending_movies: 'movie',
  trending_shows: 'show',
  trending_games: 'game',
}

async function loadFromTrending(mediaType) {
  const sources = mediaType ? [`trending_${mediaType.toLowerCase()}`] : Object.keys(trendingTypes)
  if (mediaType && !trendingTypes[sources[0]]) return []

  const lists = await findSectionLists({ per_page: 100 })
  const results = []
  for (const source of sources) {
    const list = lists.find((l) => l.update_source === source)
    if (!list) continue
    try {
      const entries = await sectionListItems(list.guid, mediaType, 10)
      for (const item of entries)
        results.push({ ...item, type: item.type || trendingTypes[source] })
    } catch (error) {
      logger.error(`Error loading trending ${source}:`, error)
    }
  }

  const slides = results
    .filter(posterPath)
    .sort(() => Math.random() - 0.5)
    .slice(0, 20)
  return isMusic.value ? carouselItems(slides) : slides
}

const { items, loading } = useSectionData({
  section: () => props.section,
  mediaType: () => props.mediaType,
  mapRendered: carouselItems,
  loader: async () => {
    const { mediaType } = props
    const config = props.section.config || {}
    const hasListSource = config.list_guid || config.list_update_source
    const sourceType = config.source_type || (hasListSource ? 'list' : 'trending')
    if (sourceType === 'dynamic_search') {
      return carouselItems(await loadFromDynamicSearch(config.filters || {}))
    }
    if (sourceType === 'list') {
      let guid = config.list_guid
      if (!guid && config.list_update_source) {
        try {
          guid = (await sectionListBySource(config.list_update_source))?.guid
        } catch (error) {
          logger.error('Error resolving carousel list:', error)
        }
      }
      if (guid) return carouselItems(await sectionListItems(guid, mediaType, config.max_items))
    }
    return loadFromTrending(mediaType)
  },
})

watch(items, fetchShowResumeInfo)
</script>
