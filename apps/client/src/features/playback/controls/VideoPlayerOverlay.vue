<template>
  <div
    class="video-player-overlay"
    :data-test="browser ? 'browser-playback' : 'native-playback'"
    :class="[
      browser ? 'custom-controls-overlay' : 'native-playback',
      { 'controls-hidden': !controlsVisible },
    ]"
    @mousemove="showControls"
    @wheel="wheel"
    @dblclick="doubleClick"
    @pointerdown="touchStart"
    @pointermove="touchMove"
    @pointerup="touchEnd"
    @pointercancel="clearTouch"
    @touchstart="showControls"
    @focusin="showControls"
    @focusout="showControls"
    @click="showControls"
  >
    <q-btn
      v-if="locked && controlsVisible"
      class="unlock"
      round
      icon="mdi-lock-open-outline"
      :aria-label="label('unlock')"
      @click="locked = false"
    />
    <div v-if="feedback" role="status" class="gesture-feedback">
      <q-icon :name="feedback.icon" /> {{ feedback.value }}%
    </div>
    <div v-if="retry && !loaded" role="status" class="reconnecting">
      {{ label('retry') }} · {{ retry }}/{{ desktopRetryDelays.length }}
    </div>
    <PlayerControls
      v-show="!locked"
      v-model:preview="preview"
      v-model:panel="panel"
      :controls-visible="controlsVisible"
      :native-player="!browser"
      :fullscreen="fullscreen"
      :pad-enabled="!mini"
      v-model:locked="locked"
      :title="title"
      :subtitle="subtitle"
      :busy="busy || (loaded ? '' : $t('playPage.startingPlayback'))"
      :is-paused="isPaused"
      :position="position"
      :duration="duration"
      :rate="rate"
      :buffered-until="position + bufferedSeconds"
      :item-guid="itemGuid"
      :offline="offline"
      :markers="markers"
      :embedded-chapters="metrics.chapters"
      :trickplay="trickplay"
      :next-up="!inParty ? nextUp : null"
      :skip="skip"
      @skip="emit('skip', $event)"
      :show-navigation="showNavigation"
      :playlist="playlist"
      :has-previous="hasPrevious"
      :has-next="hasNext"
      :volume="volume"
      :muted="muted"
      :tracks="tracks"
      :can-party="canParty"
      :in-party="inParty"
      @select-audio="$emit('select-audio', $event)"
      @select-subtitle="$emit('select-subtitle', $event)"
      @party="runAction('party')"
      @activity="showControls"
      @background="backgroundClick"
      @dismiss="dismiss"
      @close="$emit('close')"
      @previous="$emit('previous')"
      @next="$emit('next')"
      @cancel-next="$emit('cancel-next')"
      @seek="$emit('seek', $event)"
      @seek-to="$emit('seek-to', $event)"
      @toggle-pause="$emit('toggle-pause')"
      @toggle-mute="toggleMute"
      @volume-change="adjustVolume"
      @toggle-fullscreen="$emit('toggle-fullscreen')"
    >
      <template #window-control>
        <PlayerMediaActions
          :media="mediaState"
          :loaded="loaded"
          :offline="offline"
          @toggle-favorite="runAction('toggle-favorite')"
          @identify-song="runAction('identify-song')"
          @report-problem="runAction('report-problem')"
        >
          <q-btn
            v-if="!offline && itemGuid && !inParty"
            flat
            round
            icon="mdi-devices"
            :title="label('transfer')"
            :aria-label="label('transfer')"
            :aria-expanded="panel === 'handoff'"
            @click="toggle('handoff')"
          />
          <q-btn
            v-if="browser?.pipSupported || metrics.pipSupported"
            flat
            round
            :icon="
              browser?.isPip
                ? 'mdi-picture-in-picture-bottom-right-outline'
                : 'mdi-picture-in-picture-bottom-right'
            "
            :aria-label="$t(browser?.isPip ? 'player.exitPip' : 'player.pip')"
            :title="$t(browser?.isPip ? 'player.exitPip' : 'player.pip')"
            @click="pictureInPicture"
          />
          <slot name="window-control" />
        </PlayerMediaActions>
      </template>
      <template #previous-tooltip="{ label: text }">
        <EpisodeNavTooltip
          v-if="previousEpisode"
          :episode="previousEpisode"
          :fallback-label="text"
        />
      </template>
      <template #next-tooltip="{ label: text }">
        <EpisodeNavTooltip v-if="nextEpisode" :episode="nextEpisode" :fallback-label="text" />
      </template>
      <template #panels>
        <div v-if="panel === 'quality'" class="panel">
          <strong>{{ $t('player.quality') }}</strong>
          <q-btn
            v-for="(level, i) of qualityChoices"
            :key="i"
            flat
            no-caps
            :label="level.label || level.height + 'p'"
            :aria-current="quality === i"
            :icon="quality === i ? 'mdi-check' : undefined"
            :disable="level.source === 'release' || level.is_available === false"
            @click="chooseQuality(i)"
          >
            <q-badge v-if="level.source === 'release'" color="grey" class="q-ml-sm">
              {{ $t('player.downloadRequired') }}
            </q-badge>
            <q-badge v-else-if="level.sourceOnly" color="grey" class="q-ml-sm">
              {{ $t('player.sourceFile') }}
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
          </q-btn>
        </div>
        <div v-if="panel === 'handoff'" class="panel">
          <PlaybackHandoff :guid="itemGuid" :position="position" @sent="runAction('close')" />
        </div>
        <div v-if="panel === 'settings'" class="panel">
          <q-btn
            flat
            no-caps
            icon="mdi-book-open-page-variant-outline"
            :label="label('chapters')"
            @click="toggle('chapters')"
          />

          <label
            >{{ label('brightness') }} · {{ Math.round((brightness + 100) / 2) }}%
            <input
              type="range"
              min="-100"
              max="100"
              :value="brightness"
              @input="adjustBrightness($event.target.valueAsNumber)"
            />
          </label>
          <label
            >{{ $t('playPage.speed') }}
            <select :value="rate" @change="$emit('speed', Number($event.target.value))">
              <option
                v-for="speed in [0.5, 0.75, 1, 1.25, 1.5, 1.75, 2]"
                :key="speed"
                :value="speed"
              >
                {{ speed }}×
              </option>
            </select>
          </label>
          <template v-if="desktop">
            <label v-for="(values, key) in colors" :key="key"
              >{{ label(key) }}
              <select v-model="settings[key]">
                <option v-for="(color, name) in values" :key="name" :value="color">
                  {{ label(name) }}
                </option>
              </select>
            </label>
            <label v-for="(range, key) in ranges" :key="key"
              >{{ label(key) }} · {{ settings[key] }}{{ key === 'size' ? '%' : ' ms' }}
              <input
                type="range"
                :min="range[0]"
                :max="range[1]"
                :step="range[2]"
                v-model.number="settings[key]"
              />
            </label>
            <q-btn
              flat
              no-caps
              :icon="settings.dialogue ? 'mdi-checkbox-marked' : 'mdi-checkbox-blank-outline'"
              :aria-pressed="settings.dialogue"
              :label="label('dialogue')"
              @click="settings.dialogue = !settings.dialogue"
            />
            <q-btn
              flat
              no-caps
              :label="label('reset')"
              @click="Object.assign(settings, defaults)"
            />
          </template>
          <q-btn
            flat
            no-caps
            icon="mdi-restart"
            :label="$t('playPage.nativePlayback.restart')"
            @click="runAction('restart')"
          />
        </div>
        <div v-if="panel === 'info'" class="panel">
          <strong>{{ $t('player.streamInfo') }}</strong>
          <div v-if="transcoding != null">
            {{ transcoding ? $t('player.transcode') : label('direct') }}
          </div>
          <div v-if="videoBitrateLimit">
            {{ $t('player.videoLimit', { rate: $n(videoBitrateLimit / 1000000) }) }}
          </div>
          <q-btn
            v-if="adminStreamInfo"
            flat
            no-caps
            icon="mdi-file-document-outline"
            :label="$t('player.sourceFile')"
            @click="runAction('source-info')"
          />
          <div v-for="line in details" :key="line">{{ line }}</div>
          <div v-for="(notice, index) in notices" :key="index" data-test="notice">
            {{ $t('playPage.nativePlayback.notice.' + notice.kind, noticeParams(notice)) }}
          </div>
        </div>
      </template>
      <template #tools-before>
        <q-btn
          flat
          round
          icon="mdi-lock-outline"
          :title="label('lock')"
          :aria-label="label('lock')"
          @click="lock"
        />
        <q-btn
          flat
          round
          :icon="zoom ? 'mdi-fit-to-screen-outline' : 'mdi-aspect-ratio'"
          :title="label(zoom ? 'fit' : 'fill')"
          :aria-label="label(zoom ? 'fit' : 'fill')"
          @click="changeZoom"
        />
        <q-btn
          flat
          round
          icon="mdi-quality-high"
          :title="$t('player.quality')"
          :aria-label="$t('player.quality')"
          :aria-expanded="panel === 'quality'"
          @click="toggle('quality')"
        />
      </template>
      <q-btn
        flat
        round
        icon="mdi-information-outline"
        :aria-label="$t('player.streamInfo')"
        :title="$t('player.streamInfo')"
        :aria-expanded="panel === 'info'"
        @click="toggle('info')"
      />
      <q-btn
        flat
        round
        icon="mdi-cog-outline"
        data-test="native-settings"
        :aria-expanded="panel === 'settings'"
        :aria-label="$t('userMenu.settings')"
        :title="$t('userMenu.settings')"
        @click="toggle('settings')"
      />
    </PlayerControls>
  </div>
</template>

<script setup>
import { desktopRetryDelays } from 'src/features/playback/native/useDesktopContinuity'
import PlayerControls from './PlayerControls.vue'
import EpisodeNavTooltip from './EpisodeNavTooltip.vue'
import PlayerMediaActions from './PlayerMediaActions.vue'
import { getNativePlayer } from 'src/platform/nativePlayer'
import { Notify } from 'quasar'
import {
  defineAsyncComponent,
  reactive,
  computed,
  onMounted,
  onBeforeUnmount,
  watch,
  ref,
  getCurrentInstance,
} from 'vue'
import { useInterval } from 'src/shared/composables/useInterval'
import { formatTime } from 'src/shared/composables/useMediaFormatters'
import { useControlsAutoHide } from './useControlsAutoHide'
import { usePlayerInput } from './usePlayerInput'
import { logger } from 'src/shared/utils/logger'

const PlaybackHandoff = defineAsyncComponent(
  () => import('src/features/remote-control/PlaybackHandoff.vue'),
)
const props = defineProps({
  previousEpisode: Object,
  nextEpisode: Object,
  browser: Object,
  mini: Boolean,
  busy: String,
  mediaState: { type: Object, default: () => ({}) },
  adminStreamInfo: Boolean,
  videoBitrateLimit: Number,
  markers: Array,
  bufferedSeconds: { type: Number, default: 0 },
  desktop: Boolean,
  fullscreen: Boolean,
  itemGuid: String,
  offline: Boolean,
  retry: Number,
  quality: Number,
  qualities: { type: Array, default: () => [] },
  transcoding: { type: Boolean, default: null },
  trickplay: Object,
  nextUp: Object,
  skip: Array,
  inParty: Boolean,
  canParty: { type: Boolean, default: true },
  showNavigation: Boolean,
  playlist: Boolean,
  hasPrevious: Boolean,
  hasNext: Boolean,
  rate: { type: Number, default: 1 },
  subtitle: { type: String, default: '' },
  title: { type: String, default: '' },
  position: { type: Number, default: 0 },
  duration: { type: Number, default: 0 },
  loaded: { type: Boolean, default: true },
  notices: { type: Array, default: () => [] },
  isPaused: { type: Boolean, default: false },
  /**
   * The decoder's track list, or `null` before one has arrived.
   *
   * `null` rather than an empty list: "not read yet" and "this file has no
   * subtitle tracks" are different, and the panel must not claim the second while
   * the first is true.
   */
  tracks: { type: Object, default: null },
})

const emit = defineEmits([
  'toggle-favorite',
  'identify-song',
  'report-problem',
  'source-info',
  'pip',
  'volume-status',
  'skip',
  'cancel-next',
  'property',
  'change-quality',
  'previous',
  'next',
  'party',
  'speed',
  'seek-to',
  'close',
  'restart',
  'select-audio',
  'select-subtitle',
  'toggle-pause',
  'seek',
  'toggle-fullscreen',
])
const instance = getCurrentInstance()
const label = (key) => instance.proxy.$t('playPage.nativePlayback.' + key)
const locked = ref(false)
const volume = ref(100)
function reflectVolume(level) {
  volume.value = Math.round(level * 100)
}
defineExpose({ reflectVolume })
const muted = ref(false)
watch(
  [() => props.browser?.volume, () => props.browser?.muted],
  ([level, silent]) => {
    if (level != null) reflectVolume(level)
    if (silent != null) muted.value = silent
  },
  { immediate: true },
)
watch([volume, muted], () => emit('volume-status', muted.value ? 0 : volume.value / 100))
const brightness = ref(0)
const zoom = ref(false)
const metrics = ref({})
const details = computed(() => {
  const m = metrics.value
  const kb = (k) => (Number(m[k]) > 0 ? Math.round(Number(m[k]) / 1000) + ' kbit/s' : '')
  return [
    [
      m.width && m.height && m.width + ' × ' + m.height,
      m['video-format'],
      Number(m['container-fps']) > 0 && Number(m['container-fps']).toFixed(2) + ' FPS',
      kb('video-bitrate'),
    ],
    [
      m['audio-codec-name'],
      m['audio-params/channel-count'] && m['audio-params/channel-count'] + ' ch',
      kb('audio-bitrate'),
    ],
    [
      m['hwdec-current'] && 'HWDec · ' + m['hwdec-current'],
      m['frame-drop-count'] && label('drops') + ' ' + m['frame-drop-count'],
    ],
  ]
    .map((row) => row.filter(Boolean).join(' · '))
    .filter(Boolean)
})
async function refreshMetrics(initial = false) {
  if (!props.loaded) return
  if (props.browser) {
    const video = props.browser.videoElement
    metrics.value = {
      width: video?.videoWidth,
      height: video?.videoHeight,
      'frame-drop-count': video?.getVideoPlaybackQuality?.().droppedVideoFrames,
    }
    return
  }
  const id = props.itemGuid
  const data = await getNativePlayer()
    ?.metrics?.()
    .catch(() => null)
  if (!data || id !== props.itemGuid) return
  metrics.value = data
  if (initial) {
    if (data.volume != null) volume.value = Math.round(Number(data.volume))
    muted.value = data.mute === 'yes'
    zoom.value = Number(data.panscan) > 0
    brightness.value = Number(data.brightness) || 0
  }
}
watch(
  [() => props.loaded, () => props.itemGuid],
  ([, id], [, previous]) => {
    if (id !== previous) metrics.value = {}
    void refreshMetrics(true)
  },
  { immediate: true },
)
useInterval(
  () => {
    if (panel.value === 'info') void refreshMetrics()
  },
  1000,
  { immediate: true },
)
const qualityChoices = computed(() => {
  if (props.browser && props.qualities.length) return props.qualities
  return [{ label: instance.proxy.$t('player.autoQuality') }, ...props.qualities]
})
function chooseQuality(i) {
  dismiss()
  if (props.quality !== i) emit('change-quality', i)
}
function adjustVolume(value) {
  volume.value = Math.min(100, Math.max(0, Math.round(value)))
  if (muted.value) {
    muted.value = false
    emit('property', 'mute', false)
  }
  emit('property', 'volume', volume.value)
  showControls()
}
function adjustBrightness(value) {
  brightness.value = Math.min(100, Math.max(-100, Math.round(value)))
  emit('property', 'brightness', brightness.value)
}
function toggleMute() {
  if (!volume.value) return adjustVolume(50)
  muted.value = !muted.value
  emit('property', 'mute', muted.value)
}
function changeZoom() {
  zoom.value = !zoom.value
  emit('property', 'panscan', zoom.value ? 1 : 0)
}
function lock() {
  dismiss()
  locked.value = true
  preview.value = null
}
const preview = ref(null)
const panel = ref('')
function toggle(name) {
  panel.value = panel.value === name ? '' : name
  showControls()
}
watch(panel, (name) => {
  if (name === 'info' || name === 'chapters') void refreshMetrics()
  showControls()
})
function runAction(action) {
  dismiss()
  emit(action)
}
function dismiss() {
  panel.value = ''
  showControls()
}
async function pictureInPicture() {
  dismiss()
  if (props.browser) return emit('pip')
  const active = await getNativePlayer()
    ?.enterPictureInPicture?.()
    .catch(() => false)
  if (!active) Notify.create({ message: instance.proxy.$t('player.pipUnavailable') })
}
watch([() => props.itemGuid, () => props.mini], () => {
  dismiss()
  preview.value = null
  locked.value = false
})
const { controlsVisible, showControls } = useControlsAutoHide({
  isPlayingRef: computed(() => props.loaded && !props.isPaused && !props.busy && !props.mini),
  isDraggingRef: computed(() => panel.value !== '' || preview.value !== null),
})
const {
  wheel,
  backgroundClick,
  doubleClick,
  feedback,
  touchStart,
  touchMove,
  touchEnd,
  clearTouch,
} = usePlayerInput(props, emit, {
  locked,
  panel,
  controlsVisible,
  showControls,
  togglePanel: toggle,
  dismiss,
  brightness,
  volume,
  adjustBrightness,
  adjustVolume,
  toggleMute,
})

let volumeListener
onMounted(() => {
  if (!props.browser)
    volumeListener = Promise.resolve(getNativePlayer()?.listenVolume?.(reflectVolume)).catch(
      (error) => logger.warn('Volume listener unavailable', error),
    )
  showControls()
})
onBeforeUnmount(() => {
  if (volumeListener)
    void volumeListener
      .then((listener) => listener?.remove())
      .catch((error) => logger.warn('Volume listener cleanup failed', error))
})

const ranges = {
  size: [50, 250, 10],
  subDelay: [-10000, 10000, 100],
  audioDelay: [-2000, 2000, 50],
}
const colors = {
  color: { white: '#FFFFFF', yellow: '#FFDD55', blue: '#86DAFF' },
  background: { transparent: '#00000000', dark: '#A6000000', black: '#FF000000' },
}
const defaults = {
  size: 100,
  subDelay: 0,
  audioDelay: 0,
  dialogue: false,
  color: colors.color.white,
  background: colors.background.transparent,
}
const settings = reactive({ ...defaults })
const styleKey = 'streamarr:mpv:style'
if (props.desktop) {
  try {
    const saved = JSON.parse(localStorage.getItem(styleKey) || '{}')
    for (const [key, values] of Object.entries(colors))
      if (Object.values(values).includes(saved[key])) settings[key] = saved[key]
    if (saved.size >= 50 && saved.size <= 250) settings.size = Number(saved.size)
    settings.dialogue = saved.dialogue === true
  } catch {
    /* settings are optional */
  }
}
const properties = computed(() => ({
  'sub-scale': settings.size / 100,
  'sub-color': settings.color,
  'sub-back-color': settings.background,
  'sub-delay': settings.subDelay / 1000,
  'audio-delay': settings.audioDelay / 1000,
  dialogBoost: settings.dialogue,
}))
watch(
  [() => props.loaded, properties],
  ([loaded, values], [wasLoaded, old = {}]) => {
    if (!props.desktop || !loaded) return
    for (const [key, value] of Object.entries(values))
      if (!wasLoaded || old[key] !== value) emit('property', key, value)
    const { size, color, background, dialogue } = settings
    try {
      localStorage.setItem(styleKey, JSON.stringify({ size, color, background, dialogue }))
    } catch {
      /* optional */
    }
  },
  { immediate: true },
)

/** The interpolation values for one notice, formatted for the current locale. */
function noticeParams(notice) {
  if (notice?.kind !== 'resuming') return {}
  return { position: formatTime(notice.position_seconds) }
}
</script>

<style scoped>
.gesture-feedback,
.reconnecting {
  position: absolute;
  top: 15%;
  left: 50%;
  transform: translateX(-50%);
  background: #09121dee;
  border-radius: 20px;
  padding: 8px 18px;
  z-index: 2;
  pointer-events: none;
}
.gesture-feedback {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 16px;
}
.native-playback {
  position: fixed;
  z-index: 2001;
}
.custom-controls-overlay {
  position: absolute;
  z-index: 10;
  overflow: hidden;
}
.video-player-overlay {
  touch-action: none;
  inset: 0;
  color: white;
  font-variant-numeric: tabular-nums;
  --gutter: clamp(16px, 2vw, 48px);
}

.controls-hidden {
  cursor: none;
}
.unlock {
  position: absolute;
  z-index: 3;
  background: #07101ef0;
  top: 20px;
  right: var(--gutter);
}
.panel input {
  --played: 50%;
}
</style>
