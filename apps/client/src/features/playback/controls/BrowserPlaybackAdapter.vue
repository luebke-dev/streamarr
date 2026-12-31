<template>
  <VideoPlayerOverlay
    :browser="browser"
    :mini="mini"
    :item-guid="itemGuid"
    :media-state="mediaState"
    :busy="playerState.isSeeking ? $t('player.seeking') : ''"
    :is-paused="!playerState.isPlaying"
    :position="position"
    :duration="duration"
    :buffered-seconds="
      Math.max(0, (playerState.bufferedAmount ?? 0) - (playerState.streamPosition ?? 0))
    "
    :fullscreen="isFullscreen"
    :tracks="tracks"
    :qualities="qualityLevels"
    :quality="currentQuality"
    :rate="rate"
    @select-audio="selectAudioTrack"
    @select-subtitle="selectSubtitle"
    @change-quality="selectQuality"
    @toggle-pause="emit('toggle-play')"
    @seek="skip"
    @seek-to="emit('seek', $event)"
    @restart="emit('seek', 0)"
    @speed="setSpeed"
    @property="applyProperty"
    @pip="togglePip"
  >
    <template #window-control>
      <slot name="window-control" />
    </template>
  </VideoPlayerOverlay>
</template>

<script setup>
import { ref, computed, watch, onMounted, onBeforeUnmount } from 'vue'
import { usePictureInPicture } from './usePictureInPicture'
import { useMediaTracks } from './useMediaTracks'
import VideoPlayerOverlay from './VideoPlayerOverlay.vue'

// Only adapt Video.js to the shared controls. All common props and actions
// (including favorite, report, party and navigation) pass through to the overlay.
const props = defineProps({
  mini: Boolean,
  itemGuid: String,
  mediaState: { type: Object, default: () => ({}) },
  playerState: { type: Object, default: () => ({}) },
})
const emit = defineEmits([
  'seek',
  'change-audio-track',
  'toggle-play',
  'toggle-mute',
  'volume-change',
  'select-quality',
])

const videoElement = computed(() => props.playerState.videoElement)
const player = computed(() => props.playerState.player)
const duration = computed(() => props.playerState.totalDuration ?? 0)
const position = computed(
  () => (props.playerState.transcodeStartPosition ?? 0) + (props.playerState.streamPosition ?? 0),
)
const volume = ref(0.6)
const muted = ref(false)
const rate = ref(1)
const isFullscreen = ref(false)
const { isPip, pipSupported, togglePip } = usePictureInPicture(videoElement)
const browser = computed(() => ({
  videoElement: videoElement.value,
  volume: volume.value,
  muted: muted.value,
  pipSupported: pipSupported.value,
  isPip: isPip.value,
}))

const {
  audioTracks,
  subtitleTracks,
  qualityLevels,
  currentAudioTrack,
  currentSubtitle,
  currentQuality,
  selectAudioTrack,
  selectSubtitle,
  selectQuality,
} = useMediaTracks({
  getContentId: () => props.itemGuid,
  getContentType: () => props.mediaState.contentType || 'movie',
  getPlayer: () => player.value,
  getStreamInfo: () => props.playerState.streamInfo,
  onChangeAudioTrack: (streamIndex) => emit('change-audio-track', streamIndex),
  onSelectQuality: (level) => emit('select-quality', level),
})

// The browser selects list indices, whereas mpv reports the IDs of its own tracks.
function browserTrack(track, index) {
  const { label, language } = track
  return {
    id: index,
    label: language && label !== language ? label + ' · ' + language : label,
    external: track.source === 'external',
  }
}
const tracks = computed(() => ({
  audio: audioTracks.value.map(browserTrack),
  subtitles: subtitleTracks.value.map(browserTrack),
  selectedAudio: currentAudioTrack.value,
  selectedSubtitle: currentSubtitle.value,
}))

defineExpose({ selectAudioTrack, selectSubtitle })

function skip(delta) {
  if (duration.value > 0)
    emit('seek', Math.min(duration.value, Math.max(0, position.value + delta)))
}
function applyProperty(name, value) {
  const video = videoElement.value
  if (name === 'volume') emit('volume-change', value / 100)
  else if (name === 'mute') emit('toggle-mute', value)
  else if (video && name === 'brightness')
    video.style.filter = value ? 'brightness(' + Math.max(0.1, 1 + value / 100) + ')' : ''
  else if (video && name === 'panscan') video.style.objectFit = value ? 'cover' : 'contain'
}
function setSpeed(value) {
  if (player.value?.playbackRate) player.value.playbackRate(value)
  else if (videoElement.value) videoElement.value.playbackRate = value
}
function checkFullscreen() {
  isFullscreen.value = !!document.fullscreenElement
}
onMounted(() => {
  checkFullscreen()
  document.addEventListener('fullscreenchange', checkFullscreen)
})
onBeforeUnmount(() => document.removeEventListener('fullscreenchange', checkFullscreen))

watch(
  videoElement,
  (el, _, cleanup) => {
    if (!el) return
    const sync = () => {
      volume.value = el.volume ?? 0.6
      muted.value = !!el.muted
      rate.value = el.playbackRate || 1
    }
    sync()
    el.addEventListener('volumechange', sync)
    el.addEventListener('ratechange', sync)
    cleanup(() => {
      el.removeEventListener('volumechange', sync)
      el.removeEventListener('ratechange', sync)
    })
  },
  { immediate: true },
)
</script>
