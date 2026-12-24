<template>
  <section v-if="(isShow || isSeason) && children.length" class="children-section q-mt-lg">
    <div v-if="isShow" class="season-switcher">
      <q-tabs
        :model-value="selected"
        @update:model-value="chosen = $event"
        align="left"
        no-caps
        dense
        inline-label
        outside-arrows
        mobile-arrows
        active-color="white"
        indicator-color="primary"
        :aria-label="$t('show.seasons')"
      >
        <q-tab
          v-for="season in children"
          :key="season.guid"
          :name="season.guid"
          :label="
            season.sequence_number == null
              ? season.title
              : $t('showPage.season', { number: season.sequence_number })
          "
        />
      </q-tabs>
      <q-btn
        flat
        round
        icon="mdi-information-outline"
        :aria-label="$t('mediaDetail.seasonDetails')"
        @click="
          $emit(
            'view-child',
            children.find((s) => s.guid === selected),
          )
        "
      >
        <q-tooltip>{{ $t('mediaDetail.seasonDetails') }}</q-tooltip>
      </q-btn>
    </div>
    <h5 v-else class="text-white q-mb-md">{{ $t('show.episodes') }}</h5>
    <q-linear-progress v-if="pending" indeterminate />
    <q-btn
      v-else-if="failed"
      flat
      icon="mdi-refresh"
      :label="$t('mediaDetail.retryEpisodes')"
      @click="retry++"
    />
    <p v-else-if="!episodes.length" class="text-grey-5 q-py-md">
      {{ $t('mediaDetail.noEpisodes') }}
    </p>
    <div v-else class="episodes-list">
      <EpisodeListItem
        v-for="episode in episodes"
        :key="episode.guid"
        :episode="episode"
        :current="currentEpisode === episode.guid"
        @view-child="$emit('view-child', $event)"
        @play-episode="$emit('play-episode', $event)"
      />
    </div>
  </section>

  <div v-if="isArtist && albums.length > 0" class="children-section full-width q-mt-lg">
    <h5 class="text-white q-mb-md">{{ $t('artist.discography') }}</h5>
    <SearchGrid
      v-slot="{ item: album }"
      class="results-grid full-width"
      :items="albums"
      :card-type="() => 'album'"
    >
      <div :key="albumKey(album)" class="album-item">
        <PosterCard
          type="album"
          :media="album"
          :title="album.title"
          :image-url="getMediaImageUrl(album, { preferBackdrop: false, fallback: null })"
          :subtitle="album.release_date?.slice(0, 4)"
          :couch-id="albumKey(album)"
          @click="$emit('view-child', album)"
        />
        <PosterCaption :item="album" />
      </div>
    </SearchGrid>
  </div>

  <div v-if="isAlbum && children.length > 0" class="children-section full-width q-mt-lg">
    <h5 class="text-white q-mb-md">{{ $t('album.tracks') }}</h5>
    <template v-for="disc in groupedTracks" :key="disc.discNumber">
      <h6 v-if="isMultiDisc" class="text-grey-4 q-mt-lg q-mb-sm">
        {{ $t('audioPlayer.disc', { number: disc.discNumber }) }}
      </h6>
      <q-list dark>
        <q-item
          v-for="track in disc.tracks"
          :key="track.guid"
          clickable
          class="track-item"
          :active="track.guid === activeSong"
          active-class="track-active"
          @click="$emit('play-track', track)"
        >
          <q-item-section side class="track-number">
            <q-icon v-if="track.guid === activeSong" name="mdi-equalizer" />
            <template v-else>{{ track.sequence_number || '·' }}</template>
          </q-item-section>
          <q-item-section>
            <q-item-label class="ellipsis text-weight-medium">{{ track.title }}</q-item-label>
            <q-item-label caption class="ellipsis">
              {{ musicTags(track).artist || track.description || musicTags(track).album_artist }}
            </q-item-label>
          </q-item-section>
          <q-item-section side class="track-time">
            <q-icon
              v-if="!localSong(track)"
              size="xs"
              name="mdi-cloud-download-outline"
              :aria-label="$t('audioPlayer.onDemand')"
            >
              <q-tooltip>{{ $t('audioPlayer.onDemand') }}</q-tooltip>
            </q-icon>
            {{ formatTrackDuration(track) }}
          </q-item-section>
          <q-item-section side class="q-pa-none">
            <div class="row no-wrap">
              <MusicQueueButton v-if="canQueue" @queue="$emit('queue-track', $event, track)" />
              <q-btn
                flat
                round
                dense
                icon="mdi-information-outline"
                :aria-label="$t('common.posterDetails')"
                @click.stop="$emit('view-child', track)"
              />
            </div>
          </q-item-section>
        </q-item>
      </q-list>
    </template>
  </div>
</template>

<script setup>
import { ref, watch, computed } from 'vue'
import { getMediaItemChildren } from 'src/features/library/mediaApi'
import EpisodeListItem from 'src/features/library/details/EpisodeListItem.vue'
import PosterCard from 'src/features/library/artwork/PosterCard.vue'
import PosterCaption from 'src/features/library/artwork/PosterCaption.vue'
import SearchGrid from 'src/features/search/SearchGrid.vue'
import { getMediaImageUrl } from 'src/shared/composables/useMediaFormatters'
import MusicQueueButton from 'src/features/music/MusicQueueButton.vue'
import { artistAlbums, localSong, musicTags } from 'src/features/music/musicTracks'

defineEmits(['view-child', 'play-episode', 'play-track', 'queue-track'])

const props = defineProps({
  currentSeason: String,
  currentEpisode: String,
  mediaItem: {
    type: Object,
    default: null,
  },
  children: {
    type: Array,
    default: () => [],
  },
  groupedTracks: {
    type: Array,
    default: () => [],
  },
  isShow: Boolean,
  isSeason: Boolean,
  isArtist: Boolean,
  canImport: Boolean,
  isAlbum: Boolean,
  isMultiDisc: Boolean,
  activeSong: String,
  canQueue: Boolean,
  formatTrackDuration: {
    type: Function,
    required: true,
  },
})
const albums = computed(() => artistAlbums(props.mediaItem, props.children, props.canImport))
const albumKey = (album) => album.guid || album.musicbrainz_id || album.spotify_id
const chosen = ref(null)
const pending = ref(false)
const failed = ref(false)
const retry = ref(0)
const rows = ref([])
watch(
  () => props.mediaItem?.guid,
  () => {
    chosen.value = null
  },
)
const selected = computed(() => {
  if (!props.isShow) return null
  const preferred = chosen.value ?? props.currentSeason
  return (
    props.children.find((s) => s.guid === preferred)?.guid ??
    props.children.find((s) => s.sequence_number > 0)?.guid ??
    props.children[0]?.guid
  )
})
const episodes = computed(() => (props.isSeason ? props.children : rows.value))
watch(
  [selected, retry],
  async ([guid], _, cleanup) => {
    let stale = false
    cleanup(() => {
      stale = true
    })
    rows.value = []
    failed.value = false
    pending.value = Boolean(guid)
    if (!guid) return
    try {
      const data = await getMediaItemChildren(guid, true)
      if (!stale) rows.value = data || []
    } catch {
      if (!stale) failed.value = true
    } finally {
      if (!stale) pending.value = false
    }
  },
  { immediate: true },
)
</script>

<style lang="scss" scoped>
.season-switcher {
  display: flex;
  align-items: center;
  gap: 8px;
  border-bottom: 1px solid #ffffff24;
  margin-bottom: 16px;
  color: #b5c1d1;
  .q-tabs {
    flex: 1;
    min-width: 0;
  }
  :deep(.q-tab) {
    min-height: 48px;
  }
}
.album-item {
  min-width: 0;
}

.episodes-list {
  display: flex;
  flex-direction: column;
  gap: 1rem;
}

.track-item {
  padding: 8px 4px;
  min-height: 60px;
  border-radius: 8px;
  font-variant-numeric: tabular-nums;
}
.track-active {
  color: #80d8ff;
  background: #2894fb14;
  :deep(.q-item__section--side),
  :deep(.q-item__label--caption) {
    color: #a4d5ef;
  }
}
.track-number {
  width: 36px;
  align-items: center;
  padding-right: 8px;
}
.track-time {
  flex-direction: row;
  align-items: center;
  gap: 6px;
  padding: 0 6px;
}
</style>
