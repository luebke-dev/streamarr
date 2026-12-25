<template>
  <section v-if="tracks.length" class="children-section full-width q-my-lg">
    <div class="section-header">
      <h4 class="section-title">{{ $t(personal ? 'artist.mostPlayed' : 'artist.popular') }}</h4>
      <span v-if="!personal" class="text-caption text-grey-5">ListenBrainz</span>
    </div>
    <MusicTrackList
      ranked
      :tracks="expanded ? tracks : tracks.slice(0, collapsedSize)"
      :albums="albums"
      :active-song="activeSong"
      :can-queue="canQueue"
      :format-track-duration="formatTrackDuration"
      @queue-track="(next, track) => $emit('queue-track', next, track)"
      @view-child="$emit('view-child', $event)"
      @play-track="$emit('play-track', $event, tracks)"
    />
    <q-btn
      v-if="tracks.length > collapsedSize"
      flat
      no-caps
      :aria-expanded="expanded"
      :label="expanded ? $t('artist.showLess') : $t('artist.showAll', { count: tracks.length })"
      :icon-right="expanded ? 'mdi-chevron-up' : 'mdi-chevron-down'"
      @click="expanded = !expanded"
    />
  </section>
</template>

<script setup>
import { ref, watch } from 'vue'
import { getArtistTopTracks } from 'src/features/library/mediaApi'
import MusicTrackList from './MusicTrackList.vue'

defineEmits(['play-track', 'queue-track', 'view-child'])
const props = defineProps({
  artist: { type: Object, required: true },
  albums: { type: Array, required: true },
  activeSong: String,
  canQueue: Boolean,
  formatTrackDuration: { type: Function, required: true },
})

const collapsedSize = 5
const tracks = ref([])
const expanded = ref(false)
const personal = ref(true)

watch(
  [() => props.artist.guid, () => props.artist.last_metadata_updated_at],
  async ([guid], _, onCleanup) => {
    const controller = new AbortController()
    onCleanup(() => controller.abort())
    expanded.value = false
    tracks.value = []
    // This optional list must not block the rest of the artist page when offline.
    const result = await getArtistTopTracks(guid, controller.signal).catch(() => null)
    if (controller.signal.aborted || !Array.isArray(result?.tracks)) return
    personal.value = result.source !== 'listenbrainz'
    tracks.value = result.tracks
  },
  { immediate: true },
)
</script>
