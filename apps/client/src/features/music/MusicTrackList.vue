<template>
  <q-list dark>
    <q-item
      v-for="(track, index) in tracks"
      :key="track.guid"
      clickable
      class="track-item"
      :active="track.guid === activeSong"
      active-class="track-active"
      @click="$emit('play-track', track)"
    >
      <q-item-section side class="track-number">
        <q-icon v-if="track.guid === activeSong" name="mdi-equalizer" />
        <template v-else>{{ ranked ? index + 1 : track.sequence_number || '·' }}</template>
      </q-item-section>
      <q-item-section v-if="ranked && cover(track)" class="rank-cover" avatar>
        <q-img :src="cover(track)" :ratio="1" alt="" class="rounded-borders" />
      </q-item-section>
      <q-item-section class="track-label">
        <q-item-label class="ellipsis text-weight-medium">{{ track.title }}</q-item-label>
        <q-item-label caption class="ellipsis">
          {{ caption(track) }}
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

<script setup>
import { computed } from 'vue'
import MusicQueueButton from './MusicQueueButton.vue'
import { localSong, musicPerformer, musicTags } from './musicTracks'
import { getMediaImageUrl } from 'src/shared/composables/useMediaFormatters'

defineEmits(['view-child', 'queue-track', 'play-track'])
const props = defineProps({
  tracks: { type: Array, required: true },
  albums: { type: Array, default: () => [] },
  ranked: Boolean,
  activeSong: String,
  canQueue: Boolean,
  formatTrackDuration: { type: Function, required: true },
})
const albumsById = computed(() => new Map(props.albums.map((album) => [album.guid, album])))
function caption(track) {
  if (!props.ranked) return musicPerformer(track)
  return (
    albumsById.value.get(track.parent_guid)?.title ||
    musicTags(track).album ||
    musicPerformer(track)
  )
}
function cover(track) {
  const album = albumsById.value.get(track.parent_guid)
  return getMediaImageUrl(album || track, { preferBackdrop: false, fallback: null, width: 'w185' })
}
</script>

<style lang="scss" scoped>
.track-label {
  min-width: 0;
}
.rank-cover {
  min-width: 50px;
  width: 50px;
  padding-right: 10px;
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
