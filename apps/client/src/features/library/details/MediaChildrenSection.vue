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

  <ArtistTopTracks
    v-if="isArtist && mediaItem?.guid && children.length"
    :artist="mediaItem"
    :albums="children"
    :active-song="activeSong"
    :can-queue="canQueue"
    :format-track-duration="formatTrackDuration"
    @queue-track="(next, track) => $emit('queue-track', next, track)"
    @view-child="$emit('view-child', $event)"
    @play-track="(track, tracks) => $emit('play-track', track, tracks)"
  />

  <section
    v-if="isArtist && releaseRows.length"
    class="children-section full-width q-mt-lg"
    :aria-label="$t('artist.discography')"
  >
    <MediaRowSection
      v-for="row in releaseRows"
      :key="row.key"
      class="discography-row"
      :title="$t('artist.releases.' + row.key)"
      :items="row.items"
      @item-click="$emit('view-child', $event)"
    />
  </section>

  <div v-if="isAlbum && children.length > 0" class="children-section full-width q-mt-lg">
    <h5 class="text-white q-mb-md">{{ $t('album.tracks') }}</h5>
    <template v-for="disc in groupedTracks" :key="disc.discNumber">
      <h6 v-if="isMultiDisc" class="text-grey-4 q-mt-lg q-mb-sm">
        {{ $t('audioPlayer.disc', { number: disc.discNumber }) }}
      </h6>
      <MusicTrackList
        :tracks="disc.tracks"
        :active-song="activeSong"
        :can-queue="canQueue"
        :format-track-duration="formatTrackDuration"
        @queue-track="(next, track) => $emit('queue-track', next, track)"
        @view-child="$emit('view-child', $event)"
        @play-track="$emit('play-track', $event)"
      />
    </template>
  </div>
</template>

<script setup>
import { ref, watch, computed } from 'vue'
import { getMediaItemChildren } from 'src/features/library/mediaApi'
import EpisodeListItem from 'src/features/library/details/EpisodeListItem.vue'
import MusicTrackList from 'src/features/music/MusicTrackList.vue'
import ArtistTopTracks from 'src/features/music/ArtistTopTracks.vue'
import MediaRowSection from 'src/features/library/sections/MediaRowSection.vue'
import { artistReleaseRows } from 'src/features/music/discography'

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
const releaseRows = computed(() =>
  artistReleaseRows(props.mediaItem, props.children, props.canImport),
)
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
.discography-row {
  padding-inline: 0;
}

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

.episodes-list {
  display: flex;
  flex-direction: column;
  gap: 1rem;
}
</style>
