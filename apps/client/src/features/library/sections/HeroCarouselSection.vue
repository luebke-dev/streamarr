<template>
  <div>
    <HeroCarousel
      v-if="items.length"
      :items="items"
      :item-type="itemType"
      :section-label="heroLabel"
      :primary-button-label="$t('common.watch')"
      :primary-button-label-fn="getPlayButtonLabel"
      :subtitle-fn="isMusic ? getMusicSubtitle : null"
      :empty-icon="emptyIcon"
      :empty-message="$t('common.noTrending', 'No trending items')"
      @primary-action="$emit('play-item', $event)"
      @details="$emit('navigate-to-item', $event)"
    />
    <MusicMixCards v-if="isMusic" />
    <MediaRowSection
      v-if="isMusic && items.length > 1"
      :title="section.title || t('audioPlayer.yourCollection')"
      :items="items"
      @item-click="$emit('navigate-to-item', $event)"
      @play-item="$emit('play-item', $event)"
    >
      <template #actions><MusicLibraryLinks /></template>
    </MediaRowSection>
    <div v-else-if="isMusic" class="section-container">
      <MusicLibraryLinks />
    </div>
  </div>
</template>

<script setup>
import { computed } from 'vue'
import MediaRowSection from './MediaRowSection.vue'
import MusicMixCards from 'src/features/music/MusicMixCards.vue'
import MusicLibraryLinks from './MusicLibraryLinks.vue'
import { useI18n } from 'vue-i18n'
import {
  getItemType,
  itemsForLibrary,
  libraryForType,
} from 'src/shared/composables/useMediaFormatters'
import { musicPerformer } from 'src/features/music/musicTracks'
import { posterPath } from 'src/shared/utils/posterUrls'
import HeroCarousel from 'src/features/library/home/HeroCarousel.vue'

const props = defineProps({
  section: { type: Object, required: true },
  mediaType: { type: String, default: null },
})

defineEmits(['navigate-to-item', 'play-item'])

const { t } = useI18n()

const itemType = computed(() =>
  props.mediaType ? getItemType({ media_type: props.mediaType }) : 'mixed',
)
const isMusic = computed(() => itemType.value === 'music')
const heroLabel = computed(() => {
  if (isMusic.value) return t('audioPlayer.featured')
  if (
    itemType.value === 'game' &&
    props.section.config?.source_type &&
    props.section.config.source_type !== 'trending'
  )
    return t('games')
  return ''
})

const emptyIcon = computed(() => {
  if (itemType.value === 'movie') return 'mdi-movie'
  if (itemType.value === 'show') return 'mdi-television'
  if (itemType.value === 'game') return 'mdi-gamepad-variant'
  if (itemType.value === 'music') return 'mdi-music'
  if (itemType.value === 'book') return 'mdi-book-open-page-variant'
  return 'mdi-movie'
})

function getPlayButtonLabel(item) {
  if (!item) return t('common.play')
  const type = getItemType(item)
  if (type === 'game') {
    // Don't offer a blind launch for catalog or download-only games.
    return item.availability_status === 'available' ? t('common.playGame') : null
  }
  if (type === 'book') return t(item.is_audiobook ? 'common.listen' : 'common.read')
  if (libraryForType(type) === 'MUSIC') return t('common.listen')
  return t('common.watch')
}

function getMusicSubtitle(item) {
  const type = getItemType(item)
  const label = { artist: 'artistType', song: 'trackType', album: 'albumType' }[type]
  return [label && t('audioPlayer.' + label), type !== 'artist' && musicPerformer(item)]
    .filter(Boolean)
    .join(' · ')
}

// Search hits use id, while list and trend cards use guid.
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

// The rendered layout ranks and deduplicates titles across all rows for this viewer.
const items = computed(() =>
  carouselItems(itemsForLibrary(props.section.rendered_items || [], props.mediaType)),
)
</script>
