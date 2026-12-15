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

  <div v-if="isArtist && children.length > 0" class="children-section full-width q-mt-xl">
    <h5 class="text-white q-mb-md">{{ $t('artist.discography') }}</h5>
    <div class="children-grid full-width">
      <MediaChildCard
        v-for="album in children"
        :key="album.guid"
        :child="album"
        :parent-item="mediaItem"
        kind="album"
        @view-child="$emit('view-child', $event)"
      />
    </div>
  </div>

  <div v-if="isAlbum && children.length > 0" class="children-section full-width q-mt-xl">
    <h5 class="text-white q-mb-md">{{ $t('album.tracks') }}</h5>
    <template v-for="(disc, discIndex) in groupedTracks" :key="discIndex">
      <h6 v-if="isMultiDisc" class="text-grey-4 q-mt-lg q-mb-sm">Disc {{ disc.discNumber }}</h6>
      <div class="track-list">
        <template v-for="(track, trackIndex) in disc.tracks" :key="track.guid">
          <q-separator v-if="trackIndex > 0" class="bg-grey-8" />
          <div class="track-item cursor-pointer" @click="$emit('play-track', track)">
            <div class="track-number text-grey-5">
              {{ track.sequence_number || '-' }}
            </div>
            <div class="track-info">
              <div class="text-body1 text-white ellipsis">{{ track.title }}</div>
              <div v-if="track.description" class="text-caption text-grey-5 ellipsis">
                {{ track.description }}
              </div>
            </div>
            <div class="track-duration text-grey-5">
              {{ formatTrackDuration(track) || '' }}
            </div>
          </div>
        </template>
      </div>
    </template>
  </div>
</template>

<script setup>
import { ref, watch, computed } from 'vue'
import { loadMediaChildren } from 'src/services/mediaService'
import EpisodeListItem from 'src/components/EpisodeListItem.vue'
import MediaChildCard from 'src/components/MediaChildCard.vue'

defineEmits(['view-child', 'play-episode', 'play-track'])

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
  isAlbum: Boolean,
  isMultiDisc: Boolean,
  formatTrackDuration: {
    type: Function,
    required: true,
  },
})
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
      const data = await loadMediaChildren(guid, true)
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
.children-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(150px, 1fr));
  gap: 1rem;
}

.episodes-list {
  display: flex;
  flex-direction: column;
  gap: 1rem;
}

.track-list {
  display: flex;
  flex-direction: column;
}

.track-item {
  display: flex;
  align-items: center;
  gap: 1rem;
  padding: 10px 12px;
  border-radius: 6px;
  transition: background-color 0.2s;

  &:hover {
    background-color: rgba(255, 255, 255, 0.05);
  }

  & + .track-item {
    border-top: 1px solid rgba(255, 255, 255, 0.05);
  }
}

.track-number {
  width: 32px;
  min-width: 32px;
  text-align: center;
  font-size: 0.9rem;
  font-variant-numeric: tabular-nums;
}

.track-info {
  flex: 1;
  min-width: 0;
}

.track-duration {
  min-width: 48px;
  text-align: right;
  font-size: 0.85rem;
  font-variant-numeric: tabular-nums;
}
</style>
