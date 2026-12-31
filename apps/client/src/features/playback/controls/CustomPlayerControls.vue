<template>
  <div
    class="custom-controls-overlay"
    :class="{ 'controls-hidden': !controlsVisible }"
    @mousemove="showControls"
    @focusin="showControls"
    @mouseleave="scheduleHideControls"
    @touchstart="showControls"
    @click.self="showControls"
    @wheel="handleWheel"
  >
    <PlayerControls
      v-model:preview="preview"
      v-model:panel="panel"
      :controls-visible="controlsVisible"
      :pad-enabled="!mini"
      :item-guid="itemGuid"
      :offline="offline"
      :title="title"
      :subtitle="subtitle"
      :busy="isSeeking ? $t('player.seeking') : ''"
      :is-paused="!isPlaying"
      :position="realCurrentTime"
      :duration="totalDuration"
      :buffered-until="transcodeStartPosition + bufferedAmount"
      :markers="markers"
      :trickplay="trickplay"
      :next-up="nextUp"
      :skip="skipAction"
      @skip="$emit('skip', $event)"
      :show-navigation="showEpisodeControls"
      :playlist="navigationState?.playlist"
      :has-previous="hasPreviousEpisode"
      :has-next="hasNextEpisode"
      :volume="Math.round(volumeLevel * 100)"
      :show-volume="!isMobile"
      :muted="isMuted"
      :fullscreen="isFullscreen"
      :tracks="tracks"
      :can-party="canParty"
      :in-party="inParty"
      @select-audio="selectAudioTrack"
      @select-subtitle="selectSubtitle"
      @dismiss="dismissPanel"
      @party="openParty"
      @activity="showControls"
      @background="panel ? dismissPanel() : togglePlayPause()"
      @close="$emit('back')"
      @previous="$emit('previous-episode')"
      @next="$emit('next-episode')"
      @cancel-next="$emit('cancel-next')"
      @seek="skip"
      @seek-to="$emit('seek', $event)"
      @toggle-pause="togglePlayPause"
      @toggle-mute="toggleMute"
      @volume-change="setVolume($event / 100)"
      @toggle-fullscreen="toggleFullscreen"
    >
      <template #window-control>
        <slot name="window-control" />
      </template>
      <template #previous-tooltip="{ label }">
        <EpisodeNavTooltip :episode="previousEpisodeData" :fallback-label="label" />
      </template>
      <template #next-tooltip="{ label }">
        <EpisodeNavTooltip :episode="nextEpisodeData" :fallback-label="label" />
      </template>
      <template #tools-before>
        <q-btn
          flat
          round
          icon="mdi-quality-high"
          :title="$t('player.quality')"
          :aria-label="$t('player.quality')"
        >
          <PlayerPickerMenu
            @before-show="dismissPanel"
            :header="$t('player.quality')"
            :items="qualityLevels"
            :model-value="currentQuality"
            :empty-label="$t('player.autoQuality')"
            :item-disabled="(level) => !level.is_available"
            @select="selectQuality"
          >
            <template #item="{ item: level }">
              <q-item-label>
                {{ level.label || `${level.height}p` }}
                <q-badge v-if="level.source === 'release'" color="grey" class="q-ml-sm">
                  {{ $t('player.downloadRequired') }}
                </q-badge>
                <q-badge v-else-if="level.source === 'transcode'" color="info" class="q-ml-sm">
                  {{ $t('player.transcode') }}
                </q-badge>
                <q-badge
                  v-else-if="level.is_downloaded && !level.is_current"
                  color="positive"
                  class="q-ml-sm"
                >
                  {{ $t('player.downloaded') }}
                </q-badge>
              </q-item-label>
            </template>
          </PlayerPickerMenu>
        </q-btn>
      </template>
      <PlayerSecondaryActions
        :is-mobile="isMobile"
        :is-favorited="isFavorited"
        :identifying-loading="identifyingLoading"
        :is-superuser="authStore.isSuperuser"
        :icon-size="iconSize"
        @toggle-favorite="$emit('toggle-favorite')"
        @identify-song="$emit('identify-song')"
        @report-problem="$emit('report-problem')"
        @show-info="showInfoDialog = true"
      />

      <q-btn
        v-if="pipSupported"
        flat
        round
        :aria-label="$t(isPip ? 'player.exitPip' : 'player.pip')"
        @click="togglePip"
      >
        <q-icon
          :name="
            isPip
              ? 'mdi-picture-in-picture-bottom-right-outline'
              : 'mdi-picture-in-picture-bottom-right'
          "
          :size="iconSize"
        />
        <q-tooltip>{{ isPip ? $t('player.exitPip') : $t('player.pip') }}</q-tooltip>
      </q-btn>
    </PlayerControls>
    <StreamInfoDialog v-model="showInfoDialog" :stream-info="streamInfo" />
  </div>
</template>

<script setup>
import { ref, computed, watch, onMounted, onUnmounted } from 'vue'
import { useQuasar } from 'quasar'
import { useAuthStore } from 'src/shared/session/auth'
import { usePictureInPicture } from './usePictureInPicture'
import { useKeyboardShortcuts } from './useKeyboardShortcuts'
import { useControlsAutoHide } from './useControlsAutoHide'
import { useMediaTracks } from './useMediaTracks'
import PlayerControls from './PlayerControls.vue'
import StreamInfoDialog from './StreamInfoDialog.vue'
import EpisodeNavTooltip from './EpisodeNavTooltip.vue'
import PlayerPickerMenu from 'src/features/remote-control/PlayerPickerMenu.vue'
import PlayerSecondaryActions from './PlayerSecondaryActions.vue'

const $q = useQuasar()
const authStore = useAuthStore()
const isMobile = computed(() => $q.screen.xs || $q.screen.sm)
const iconSize = computed(() => (isMobile.value ? '20px' : '24px'))

const props = defineProps({
  markers: Array,
  mini: Boolean,
  canParty: Boolean,
  inParty: Boolean,
  nextUp: Object,
  skipAction: Array,
  itemGuid: String,
  offline: Boolean,
  playerState: {
    type: Object,
    default: null,
  },
  mediaState: {
    type: Object,
    default: null,
  },
  navigationState: {
    type: Object,
    default: null,
  },
  streamState: {
    type: Object,
    default: null,
  },
  /**
   * Trickplay manifest from GET /api/stream/{session}/trickplay, or null while
   * the sprites are still being rendered. Shape: { ready, sprites[{url}],
   * interval_seconds, columns, rows, thumbnail_width, thumbnail_height }.
   */
  trickplay: {
    type: Object,
    default: null,
  },
})

const emit = defineEmits([
  'skip',
  'seek', // Emit when user wants to seek to a position (triggers new transcode)
  'change-audio-track', // Emit when user selects a different audio track (triggers retranscode)
  'toggle-play',
  'party',
  'toggle-mute',
  'volume-change',
  'toggle-fullscreen',
  'back',
  'next-episode',
  'cancel-next',
  'previous-episode',
  'toggle-favorite',
  'select-quality',
  'identify-song',
  'report-problem',
])

const videoElement = computed(() => props.playerState?.videoElement ?? null)
const player = computed(() => props.playerState?.player ?? null)
const totalDuration = computed(() => props.playerState?.totalDuration ?? 0)
const transcodeStartPosition = computed(() => props.playerState?.transcodeStartPosition ?? 0)
const streamPosition = computed(() => props.playerState?.streamPosition ?? 0)
const bufferedAmount = computed(() => props.playerState?.bufferedAmount ?? 0)
const isSeeking = computed(() => props.playerState?.isSeeking ?? false)
const isPlaying = computed(() => props.playerState?.isPlaying ?? false)
const contentId = computed(() => props.mediaState?.contentId ?? '')
const contentType = computed(() => props.mediaState?.contentType ?? 'movie')
const title = computed(() => props.mediaState?.title ?? '')
const subtitle = computed(() => props.mediaState?.subtitle ?? '')
const isFavorited = computed(() => props.mediaState?.isFavorited ?? false)
const identifyingLoading = computed(() => props.mediaState?.identifyingLoading ?? false)
const showEpisodeControls = computed(() => props.navigationState?.showEpisodeControls ?? false)
const hasPreviousEpisode = computed(() => props.navigationState?.hasPreviousEpisode ?? false)
const hasNextEpisode = computed(() => props.navigationState?.hasNextEpisode ?? false)
const previousEpisodeData = computed(() => props.navigationState?.previousEpisodeData ?? null)
const nextEpisodeData = computed(() => props.navigationState?.nextEpisodeData ?? null)
const streamInfo = computed(() => props.streamState?.streamInfo ?? null)

const preview = ref(null)
const panel = ref('')
const volumeLevel = ref(0.6)
const isMuted = ref(false)
const isFullscreen = ref(false)
const showInfoDialog = ref(false)

const { controlsVisible, showControls, scheduleHideControls } = useControlsAutoHide({
  isPlayingRef: computed(() => isPlaying.value && !isSeeking.value && !props.mini),
  isDraggingRef: computed(() => preview.value !== null || panel.value),
})

// Subtitle, audio track, and quality state — track lists + selected audio
// track come from the shared video-player store via useMediaTracks; the
// v-model (currentAudioTrack) is therefore coupled to the store state.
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
  getContentId: () => contentId.value,
  getContentType: () => contentType.value,
  getPlayer: () => player.value,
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

watch([() => props.itemGuid, () => props.mini], () => {
  panel.value = ''
  preview.value = null
})
watch(panel, showControls)
defineExpose({ selectAudioTrack, selectSubtitle })

// Computed
const realCurrentTime = computed(() => {
  return transcodeStartPosition.value + streamPosition.value
})

function dismissPanel() {
  panel.value = ''
}

function openParty() {
  dismissPanel()
  emit('party')
}

const togglePlayPause = () => emit('toggle-play')
const toggleFullscreen = () => emit('toggle-fullscreen')
const { isPip, pipSupported, togglePip } = usePictureInPicture(videoElement)

function skip(delta) {
  if (totalDuration.value > 0) {
    emit('seek', Math.min(totalDuration.value, Math.max(0, realCurrentTime.value + delta)))
  }
}

function toggleMute() {
  if (!volumeLevel.value) return setVolume(0.5)
  isMuted.value = !isMuted.value
  emit('toggle-mute', isMuted.value)
}

function setVolume(value) {
  volumeLevel.value = Math.max(0, Math.min(1, value))
  if (isMuted.value && volumeLevel.value > 0) toggleMute()
  emit('volume-change', volumeLevel.value)
}

function handleWheel(e) {
  if (e.target.closest?.('.panel')) return
  e.preventDefault()
  if (e.deltaY) setVolume(volumeLevel.value - Math.sign(e.deltaY) * 0.05)
  showControls()
}

useKeyboardShortcuts(
  {
    ' ': togglePlayPause,
    k: togglePlayPause,
    ArrowLeft: () => skip(-10),
    ArrowRight: () => skip(10),
    ArrowUp: () => setVolume(volumeLevel.value + 0.1),
    ArrowDown: () => setVolume(volumeLevel.value - 0.1),
    m: toggleMute,
    f: toggleFullscreen,
    Escape: () => {
      if (panel.value) dismissPanel()
      else if (document.fullscreenElement) toggleFullscreen()
    },
  },
  { enabled: () => !props.mini, onAction: showControls },
)

function checkFullscreen() {
  isFullscreen.value = !!document.fullscreenElement
}

onMounted(() => {
  checkFullscreen()
  document.addEventListener('fullscreenchange', checkFullscreen)
  scheduleHideControls()
})

onUnmounted(() => {
  document.removeEventListener('fullscreenchange', checkFullscreen)
})

watch(
  videoElement,
  (el, _, cleanup) => {
    if (!el) return
    const syncVolume = () => {
      volumeLevel.value = el.volume ?? 0.6
      isMuted.value = !!el.muted
    }
    syncVolume()
    el.addEventListener('volumechange', syncVolume)
    cleanup(() => el.removeEventListener('volumechange', syncVolume))
  },
  { immediate: true },
)
</script>

<style scoped>
.custom-controls-overlay {
  position: absolute;
  inset: 0;
  z-index: 10;
  overflow: hidden;
  touch-action: manipulation;
}
.controls-hidden {
  cursor: none;
}
</style>
