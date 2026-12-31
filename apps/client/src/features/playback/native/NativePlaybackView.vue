<template>
  <div
    class="native-playback"
    data-test="native-playback"
    :class="{ 'controls-hidden': !controlsVisible }"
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
    <div v-if="retry && !loaded" role="status" class="reconnecting">
      {{ label('retry') }} · {{ retry }}/{{ desktopRetryDelays.length }}
    </div>
    <PlayerControls
      v-show="!locked"
      v-model:preview="preview"
      v-model:panel="panel"
      :controls-visible="controlsVisible"
      :desktop="desktop"
      :fullscreen="fullscreen"
      :pad-enabled="desktop"
      v-model:locked="locked"
      :title="title"
      :subtitle="subtitle"
      :busy="loaded ? '' : $t('playPage.startingPlayback')"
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
      :next-up="desktop ? nextUp : null"
      :skip="desktop ? skip : null"
      @skip="emit('skip', $event)"
      :show-navigation="showNavigation"
      :playlist="playlist"
      :has-previous="hasPrevious"
      :has-next="hasNext"
      :volume="desktop ? volume : undefined"
      :muted="muted"
      :tracks="tracks"
      :can-party="desktop && canParty"
      :in-party="inParty"
      @select-audio="$emit('select-audio', $event)"
      @select-subtitle="$emit('select-subtitle', $event)"
      @party="runAction('party')"
      @activity="showControls"
      @background="dismiss"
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
      <template #panels>
        <div v-if="panel === 'quality'" class="panel">
          <strong>{{ $t('player.quality') }}</strong>
          <q-btn
            v-for="(text, i) of [$t('player.autoQuality'), ...qualities.map((q) => q.label)]"
            :key="i"
            flat
            no-caps
            :label="text"
            :aria-current="quality === i"
            :icon="quality === i ? 'mdi-check' : undefined"
            @click="chooseQuality(i)"
          />
        </div>
        <div v-if="panel === 'handoff'" class="panel">
          <DesktopHandoff :guid="itemGuid" :position="position" @sent="runAction('close')" />
        </div>
        <div v-if="panel === 'settings'" class="panel">
          <q-btn
            v-if="!offline && itemGuid && !inParty"
            flat
            no-caps
            icon="mdi-devices"
            :label="label('transfer')"
            @click="toggle('handoff')"
          />
          <q-btn
            v-if="desktop"
            flat
            no-caps
            icon="mdi-book-open-page-variant-outline"
            :label="label('chapters')"
            @click="toggle('chapters')"
          />

          <label
            >{{ label('brightness') }} · {{ brightness }}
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
          <div>{{ transcoding ? $t('player.transcode') : label('direct') }}</div>
          <div v-for="line in details" :key="line">{{ line }}</div>
          <div v-for="(notice, index) in notices" :key="index" data-test="notice">
            {{ $t('playPage.nativePlayback.notice.' + notice.kind, noticeParams(notice)) }}
          </div>
          <div v-if="hint">{{ hint }}</div>
        </div>
      </template>
      <template v-if="desktop" #tools-before>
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
        v-if="desktop || notices.length || hint"
        flat
        round
        icon="mdi-information-outline"
        :aria-label="$t('player.streamInfo')"
        :title="$t('player.streamInfo')"
        :aria-expanded="panel === 'info'"
        @click="toggle('info')"
      />
      <q-btn
        v-if="desktop"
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
import PlayerControls from 'src/features/playback/controls/PlayerControls.vue'
import { getNativePlayer } from 'src/platform/nativePlayer'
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
import { useControlsAutoHide } from 'src/features/playback/controls/useControlsAutoHide'

/**
 * What the player has to say, as structured facts.
 *
 * The core crate produces these as typed variants rather than sentences, because the
 * default language here is `en-US` and a sentence assembled in Rust could not be
 * translated afterwards — the position of a number differs between languages. Each
 * variant carries a `kind`, which is its translation key, plus whatever data the message
 * needs.
 */
const DesktopHandoff = defineAsyncComponent(
  () => import('src/features/remote-control/DesktopHandoff.vue'),
)
const props = defineProps({
  markers: Array,
  bufferedSeconds: { type: Number, default: 0 },
  desktop: Boolean,
  fullscreen: Boolean,
  itemGuid: String,
  offline: Boolean,
  retry: Number,
  quality: Number,
  qualities: { type: Array, default: () => [] },
  transcoding: Boolean,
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
  hint: { type: String, default: '' },
  notices: { type: Array, default: () => [] },
  /// Whether the shell currently reports a pause, so the button can show the other action.
  isPaused: { type: Boolean, default: false },
  /**
   * The track list from mpv, or `null` before one has arrived.
   *
   * `null` rather than an empty list: "not read yet" and "this file has no
   * subtitle tracks" are different, and the panel must not claim the second while
   * the first is true.
   */
  tracks: { type: Object, default: null },
})

const emit = defineEmits([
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
  if (!props.desktop || !props.loaded) return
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
const { controlsVisible, showControls } = useControlsAutoHide({
  isPlayingRef: computed(() => props.loaded && !props.isPaused),
  isDraggingRef: computed(() => panel.value !== '' || preview.value !== null),
})
function wheel(e) {
  if (!props.desktop || locked.value || !e.deltaY || e.target.closest('.panel')) return
  e.preventDefault()
  adjustVolume(volume.value - Math.sign(e.deltaY) * 5)
}
function doubleClick(e) {
  if (
    !props.desktop ||
    locked.value ||
    e.sourceCapabilities?.firesTouchEvents ||
    e.target.closest('button,footer,header,.up-next')
  )
    return
  emit('toggle-fullscreen')
}
function keyboard(e) {
  if (
    !props.desktop ||
    e.altKey ||
    e.ctrlKey ||
    e.metaKey ||
    e.defaultPrevented ||
    document.querySelector('.q-dialog__inner,.q-menu') ||
    e.target.closest?.('input,select,textarea,[contenteditable=true]')
  )
    return
  if (e.key === ' ' && e.target.closest?.('button:focus-visible')) return
  if (locked.value) {
    if (e.key === 'Escape') {
      locked.value = false
      showControls()
    }
    return
  }
  const action = {
    ' ': () => {
      if (!e.repeat) emit('toggle-pause')
    },
    ArrowLeft: () => emit('seek', -10),
    ArrowRight: () => emit('seek', 10),
    ArrowUp: () => adjustVolume(volume.value + 5),
    ArrowDown: () => adjustVolume(volume.value - 5),
    f: () => emit('toggle-fullscreen'),
    m: toggleMute,
    Escape: dismiss,
  }[e.key]
  if (typeof action !== 'function') return
  e.preventDefault()
  e.stopPropagation()
  showControls()
  action()
}
let touch, longPress, lastTap
function clearTouch() {
  clearTimeout(longPress)
  touch = null
}
function touchStart(e) {
  if (
    e.pointerType !== 'touch' ||
    !props.desktop ||
    locked.value ||
    e.target.closest('button,header,footer')
  )
    return
  touch = { x: e.clientX, y: e.clientY, volume: volume.value, brightness: brightness.value }
  longPress = setTimeout(() => {
    if (props.tracks) toggle('tracks')
    clearTouch()
  }, 600)
}
function touchMove(e) {
  if (!touch || e.pointerType !== 'touch') return
  const delta = (touch.y - e.clientY) / window.innerHeight
  if (Math.abs(delta) < 0.025 && !touch.moved) return
  clearTimeout(longPress)
  touch.moved = true
  if (touch.x < window.innerWidth / 2) adjustBrightness(touch.brightness + delta * 200)
  else adjustVolume(touch.volume + delta * 100)
}
function touchEnd(e) {
  if (!touch) return
  if (!touch.moved) {
    const side = touch.x / window.innerWidth
    if (
      lastTap &&
      e.timeStamp - lastTap.time < 300 &&
      Math.abs(lastTap.x - touch.x) < 60 &&
      (side < 0.4 || side > 0.6)
    ) {
      emit('seek', side < 0.4 ? -10 : 10)
      lastTap = null
    } else lastTap = { x: touch.x, time: e.timeStamp }
  }
  clearTouch()
}
onMounted(() => {
  showControls()
  window.addEventListener('keydown', keyboard, true)
})
onBeforeUnmount(() => {
  clearTouch()
  window.removeEventListener('keydown', keyboard, true)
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
.reconnecting {
  position: absolute;
  top: 15%;
  left: 50%;
  transform: translateX(-50%);
  background: #09121dee;
  border-radius: 20px;
  padding: 8px 18px;
  z-index: 2;
}
.native-playback {
  position: fixed;
  touch-action: none;
  inset: 0;
  z-index: 2001;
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
