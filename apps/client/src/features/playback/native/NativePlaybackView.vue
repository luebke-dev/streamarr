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
    <template v-if="desktop && !locked && loaded">
      <SkipOverlay
        v-if="skip?.[0]"
        :visible="true"
        :label="skip[0]"
        @skip="emit('skip', skip[1])"
      />
      <div v-if="nextUp && remaining > 0 && remaining <= 15 && preview === null" class="up-next">
        <button type="button" @click="emit('next')">
          <img
            v-if="nextUp.nextImage"
            :src="nextUp.nextImage"
            alt=""
            @error="$event.target.hidden = true"
          />
          <span
            >{{ $t('player.nextEpisode') }} · {{ remaining }} s<br />{{ nextUp.nextTitle }}</span
          >
        </button>
        <q-btn
          flat
          round
          icon="mdi-close"
          :aria-label="$t('common.cancel')"
          @click="emit('cancel-next')"
        />
      </div>
    </template>
    <div
      v-show="!locked"
      class="native-playback__inner"
      @click.self="dismiss"
      @keydown.esc="dismiss"
    >
      <header>
        <q-btn
          flat
          round
          icon="mdi-arrow-left"
          data-test="native-back"
          :aria-label="$t('common.back')"
          :title="$t('common.back')"
          @click="$emit('close')"
        />
        <div class="heading">
          <h2>{{ title }}</h2>
          <div v-if="subtitle && subtitle !== title">{{ subtitle }}</div>
        </div>
        <time class="clock">{{ clock }}</time>
      </header>

      <div v-if="!loaded" class="loading" role="status">
        <span aria-hidden="true" />{{ $t('playPage.startingPlayback') }}
      </div>
      <div v-else class="transport">
        <q-btn
          v-if="showNavigation || hasPrevious || hasNext"
          :disable="!hasPrevious"
          flat
          round
          icon="mdi-skip-previous"
          :aria-label="$t('player.previousEpisode')"
          :title="$t('player.previousEpisode')"
          @click="hasPrevious && $emit('previous')"
        />
        <q-btn
          flat
          dense
          icon="mdi-rewind-10"
          :aria-label="'-10 s'"
          data-test="native-back-10"
          @click="$emit('seek', -10)"
        />
        <q-btn
          flat
          dense
          class="main-action"
          :icon="isPaused ? 'mdi-play' : 'mdi-pause'"
          :aria-label="$t(isPaused ? 'player.play' : 'player.pause')"
          data-test="native-toggle-pause"
          @click="$emit('toggle-pause')"
        />
        <q-btn
          flat
          dense
          icon="mdi-fast-forward-10"
          :aria-label="'+10 s'"
          data-test="native-forward-10"
          @click="$emit('seek', 10)"
        />
        <q-btn
          v-if="showNavigation || hasPrevious || hasNext"
          :disable="!hasNext"
          flat
          round
          icon="mdi-skip-next"
          :aria-label="$t('player.nextEpisode')"
          :title="$t('player.nextEpisode')"
          @click="hasNext && $emit('next')"
        />
      </div>

      <footer>
        <div v-show="panel === 'tracks'" v-if="tracks" class="panel" data-test="native-tracks">
          <div class="native-playback__track">
            <label for="native-audio-track">{{ $t('playPage.nativePlayback.audioTrack') }}</label>
            <select
              id="native-audio-track"
              :value="tracks.selectedAudio ?? ''"
              data-test="native-audio-select"
              @change="
                $emit(
                  'select-audio',
                  $event.target.value === '' ? null : Number($event.target.value),
                )
              "
            >
              <option v-for="track in tracks.audio" :key="track.id" :value="track.id">
                {{ track.label
                }}<template v-if="track.external">
                  · {{ $t('playPage.nativePlayback.external') }}</template
                >
              </option>
            </select>
          </div>

          <div class="native-playback__track">
            <label for="native-subtitle-track">{{
              $t('playPage.nativePlayback.subtitleTrack')
            }}</label>
            <select
              id="native-subtitle-track"
              :value="tracks.selectedSubtitle ?? ''"
              data-test="native-subtitle-select"
              @change="
                $emit(
                  'select-subtitle',
                  $event.target.value === '' ? null : Number($event.target.value),
                )
              "
            >
              <!--
              An explicit "off" entry. mpv spells it `no`, and passing `auto`
              instead would let mpv re-select the subtitle the user just turned
              off — the distinction the composable already makes.
            -->
              <option value="">{{ $t('playPage.nativePlayback.subtitlesOff') }}</option>
              <option v-for="track in tracks.subtitles" :key="track.id" :value="track.id">
                {{ track.label
                }}<template v-if="track.external">
                  · {{ $t('playPage.nativePlayback.external') }}</template
                >
              </option>
            </select>
          </div>
        </div>
        <div v-if="panel === 'quality'" class="panel">
          <strong>{{ $t('player.quality') }}</strong>
          <q-btn
            v-for="(text, i) of [$t('player.autoQuality'), ...qualities.map((q) => q.label)]"
            :key="i"
            flat
            no-caps
            :label="text"
            :icon="quality === i ? 'mdi-check' : undefined"
            @click="chooseQuality(i)"
          />
        </div>
        <div v-if="panel === 'handoff'" class="panel">
          <DesktopHandoff :guid="itemGuid" :position="position" @sent="runAction('close')" />
        </div>
        <div v-if="panel === 'chapters'" class="panel chapter-list">
          <strong>{{ label(chapters.length ? 'chapters' : 'intervals') }}</strong>
          <button
            v-for="(chapter, i) in timeline"
            :key="i"
            type="button"
            :aria-current="
              position >= chapter.start_seconds &&
              (!timeline[i + 1] || position < timeline[i + 1].start_seconds)
            "
            @click="chooseChapter(chapter.start_seconds)"
          >
            <span v-if="trickplay" :style="trickplayFrame(trickplay, chapter.start_seconds)" />
            <span
              ><b>{{ chapter.title || (chapters.length ? '#' + (i + 1) : '') }}</b>
              {{ formatTime(chapter.start_seconds) }}</span
            >
          </button>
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
        <div class="seek-track">
          <input
            type="range"
            :style="{
              '--buffered': bufferedEnd,
              '--played':
                (duration > 0 ? Math.min(100, (displayPosition / duration) * 100) : 0) + '%',
            }"
            data-test="native-progress"
            @pointermove="hoverTimeline"
            @pointerleave="hoverTime = null"
            :aria-label="$t('common.progress')"
            :aria-valuetext="
              [formatTime(displayPosition), describe(displayPosition, $t)]
                .filter(Boolean)
                .join(' · ')
            "
            min="0"
            :max="duration || 0"
            step="any"
            :value="displayPosition"
            :disabled="!loaded || !(duration > 0)"
            @input="preview = $event.target.valueAsNumber"
            @change="commitPosition"
            @pointercancel="preview = null"
            @blur="preview = null"
            @keydown.stop="showControls"
          />
          <SeekMarkers :duration="duration" :ticks="ticks" :regions="regions" />
        </div>
        <div v-if="hoverTime !== null" class="thumbnail" :style="{ left: hoverLeft }">
          <div v-if="thumbnail" :style="thumbnail" />
          <span>{{ describe(hoverTime, $t) }}</span>
          {{ formatTime(hoverTime) }}
        </div>
        <div class="tools">
          <div class="elapsed">
            <time>{{ formatTime(displayPosition) }}</time>
            <span>/</span>
            <time>{{ duration > 0 ? formatTime(duration) : '--:--' }}</time>
          </div>
          <template v-if="desktop">
            <q-btn
              flat
              round
              :icon="muted || !volume ? 'mdi-volume-off' : 'mdi-volume-high'"
              :aria-label="$t(muted || !volume ? 'player.unmute' : 'player.mute')"
              @click="toggleMute"
            />
            <input
              class="volume"
              type="range"
              :aria-label="label('volume')"
              :title="volume + '%'"
              min="0"
              max="100"
              :value="muted ? 0 : volume"
              :style="{ '--played': (muted ? 0 : volume) + '%' }"
              @input="adjustVolume($event.target.valueAsNumber)"
            />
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
            v-if="desktop"
            flat
            round
            icon="mdi-account-group"
            :aria-label="$t('party.title')"
            :title="$t('party.title')"
            :class="{ active: inParty }"
            @click="runAction('party')"
          />
          <q-btn
            v-if="tracks"
            flat
            round
            icon="mdi-subtitles"
            data-test="native-track-menu"
            :aria-expanded="panel === 'tracks'"
            :aria-label="$t('player.audioTrack') + ' & ' + $t('player.subtitles')"
            :title="$t('player.audioTrack') + ' & ' + $t('player.subtitles')"
            @click="toggle('tracks')"
          />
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
          <q-btn
            flat
            round
            icon="mdi-fullscreen"
            data-test="native-fullscreen"
            :aria-label="$t('player.fullscreen')"
            :title="$t('player.fullscreen')"
            @click="$emit('toggle-fullscreen')"
          />
        </div>
      </footer>
    </div>
  </div>
</template>

<script setup>
import { desktopRetryDelays } from 'src/features/playback/native/useDesktopContinuity'
import SeekMarkers from 'src/features/playback/controls/SeekMarkers.vue'
import { useSeekTimeline } from 'src/features/playback/controls/useSeekTimeline'
import { usePlayerPad } from 'src/features/playback/controls/usePlayerPad'
import SkipOverlay from 'src/features/playback/markers/SkipOverlay.vue'
import { getNativePlayer } from 'src/platform/nativePlayer'
import { trickplayCell } from 'src/features/playback/controls/trickplayFrame'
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
  showNavigation: Boolean,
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
const remaining = computed(() => Math.ceil(props.duration - props.position))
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
function chooseChapter(seconds) {
  dismiss()
  emit('seek-to', seconds)
}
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
  hoverTime.value = null
}
const hoverTime = ref(null)
const hoverLeft = ref('50%')
// CSS background requests bypass the desktop network bridge. Use the same
// pinned transport as playback and retain only the last few hovered sheets.
const cell = computed(() => trickplayCell(props.trickplay, hoverTime.value))
const sheetUrl = computed(() => cell.value?.url)
const sheets = reactive(new Map())
watch(
  () => props.itemGuid,
  () => sheets.clear(),
)
watch(sheetUrl, async (url, _, cleanup) => {
  if (!props.trickplay?.viaShell || !url || sheets.has(url)) return
  const controller = new AbortController()
  cleanup(() => controller.abort())
  try {
    const response = await fetch(url, { signal: controller.signal })
    if (!response.ok || controller.signal.aborted) return
    const blob = await response.blob()
    if (blob.type !== 'image/webp' || controller.signal.aborted) return
    const reader = new FileReader()
    reader.onload = () => {
      if (controller.signal.aborted) return
      if (sheets.size >= 4) sheets.delete(sheets.keys().next().value)
      sheets.set(url, reader.result)
    }
    reader.readAsDataURL(blob)
  } catch {
    // The time and chapter label stay usable while the sheet is unavailable.
  }
})
const thumbnail = computed(() => {
  if (!cell.value) return null
  const { url, ...style } = cell.value
  const image = props.trickplay?.viaShell ? sheets.get(url) : url
  return image ? { ...style, backgroundImage: `url(${image})` } : null
})
function hoverTimeline(event) {
  if (!props.duration || !props.loaded) return
  const rect = event.currentTarget.getBoundingClientRect()
  if (!rect.width) return
  const fraction = Math.max(0, Math.min(1, (event.clientX - rect.left) / rect.width))
  hoverTime.value = fraction * props.duration
  hoverLeft.value = 'clamp(92px,' + event.clientX + 'px,calc(100% - 92px))'
}
const preview = ref(null)
const displayPosition = computed(() => Math.max(0, preview.value ?? props.position))
const bufferedEnd = computed(() => {
  const end = props.position + props.bufferedSeconds
  if (!(props.duration > 0) || !(props.bufferedSeconds > 0) || !Number.isFinite(end)) return '0%'
  return Math.min(100, (100 * end) / props.duration) + '%'
})
function commitPosition(event) {
  const target = event.target.valueAsNumber
  preview.value = null
  showControls()
  if (props.loaded && props.duration > 0 && Number.isFinite(target)) emit('seek-to', target)
}

const panel = ref('')
const clockFormat = new Intl.DateTimeFormat(undefined, { hour: '2-digit', minute: '2-digit' })
const clock = ref(clockFormat.format(new Date()))
useInterval(
  () => {
    clock.value = clockFormat.format(new Date())
  },
  1000,
  { immediate: true },
)
function toggle(name) {
  panel.value = panel.value === name ? '' : name
  if (panel.value === 'info' || panel.value === 'chapters') void refreshMetrics()
  showControls()
}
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
const { chapters, regions, ticks, describe } = useSeekTimeline(
  props,
  () => props.duration,
  () => metrics.value.chapters || [],
)
const timeline = computed(() => {
  if (chapters.value.length) return chapters.value
  const interval = Math.max(60, Math.ceil(props.duration / 1200) * 60)
  return Array.from({ length: Math.ceil(props.duration / interval) }, (_, i) => ({
    start_seconds: i * interval,
  }))
})
usePlayerPad({ props, emit, panel, toggle, dismiss, showControls, locked })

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
.chapter-list button {
  display: flex;
  align-items: center;
  text-align: left;
  background: #ffffff0b;
  color: inherit;
  gap: 12px;
  border: 0;
  border-radius: 8px;
  overflow: hidden;
  padding: 8px;
  cursor: pointer;
}
.chapter-list button[aria-current='true'] {
  background: #256eaa66;
}
.chapter-list button span:first-child {
  flex-shrink: 0;
  border-radius: 5px;
}
.chapter-list b {
  display: block;
}
.native-playback :focus-visible {
  outline: 2px solid #88ceff;
  outline-offset: 2px;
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
.native-playback__inner {
  position: absolute;
  inset: 0;
  display: grid;
  grid-template-rows: auto 1fr auto;
  background: linear-gradient(#030910cc, #0002 30%, #0002 60%, #030910ed);
  transition: opacity 0.2s;
}
.controls-hidden {
  cursor: none;
}
.controls-hidden .native-playback__inner {
  opacity: 0;
  pointer-events: none;
}
header,
.tools,
.elapsed,
.transport,
.loading {
  display: flex;
  align-items: center;
  gap: 12px;
}
header {
  padding: 18px var(--gutter);
}
.heading {
  min-width: 0;
  flex: 1;
  text-shadow: 0 1px 5px #000;
}
.heading > * {
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
h2,
.clock {
  margin: 0;
  font-size: 20px;
  font-weight: 650;
  line-height: 1.4;
  letter-spacing: normal;
}
.heading div {
  color: #fffd;
  font-size: 15px;
}
.transport,
.loading {
  position: absolute;
  top: 50%;
  left: 50%;
  transform: translate(-50%, -50%);
  gap: clamp(8px, 3vw, 34px);
}
.loading {
  background: #030910df;
  border-radius: 32px;
  padding: 14px 22px;
  gap: 12px;
}
.loading span {
  width: 20px;
  height: 20px;
  border: 2px solid #fff4;
  border-top-color: white;
  border-radius: 50%;
  animation: spin 1s linear infinite;
}
@keyframes spin {
  to {
    transform: rotate(360deg);
  }
}
.transport :deep(.q-btn) {
  width: 52px;
  height: 52px;
  border-radius: 50%;
  background: #03091066;
}
.transport :deep(.q-btn.disabled) {
  opacity: 0.35 !important;
}
.transport :deep(.q-icon) {
  font-size: 32px;
}
.transport .main-action {
  width: 76px;
  height: 76px;
  background: #fff;
  color: #030910;
}
.main-action :deep(.q-icon) {
  font-size: 48px;
}
footer {
  grid-row: 3;
  position: relative;
  padding: 0 var(--gutter) 18px;
}
.tools {
  gap: 6px;
}
.elapsed {
  margin-right: auto;
  font-size: 16px;
  gap: 8px;
}
.elapsed > :not(:first-child) {
  color: #ffffffbd;
}
.active,
[aria-expanded='true'] {
  color: #64b6ff;
}
.seek-track {
  position: relative;
}
.seek-track input[type='range'] {
  background-image: linear-gradient(
    to right,
    #2997ff var(--played),
    #ffffffa6 var(--played),
    #ffffffa6 var(--buffered),
    #ffffff42 var(--buffered)
  );
}
.seek-track .seek-markers {
  inset-inline: 7.5px;
}
.seek-track input::-webkit-slider-thumb {
  position: relative;
  z-index: 1;
}
.thumbnail span {
  display: block;
  max-width: 168px;
  overflow: hidden;
  white-space: nowrap;
  text-overflow: ellipsis;
}
input[type='range'] {
  display: block;
  appearance: none;
  width: 100%;
  margin: 0;
  height: 32px;
  cursor: pointer;
  background: linear-gradient(to right, #2997ff var(--played), #ffffff42 var(--played)) center /
    100% 5px no-repeat;
}
input::-webkit-slider-thumb {
  appearance: none;
  width: 15px;
  height: 15px;
  border-radius: 50%;
  background: white;
  box-shadow: 0 1px 6px #0007;
}
.panel {
  position: absolute;
  right: var(--gutter);
  bottom: 100%;
  display: grid;
  gap: 14px;
  padding: 20px;
  background: #09121df7;
  border: 1px solid #ffffff24;
  border-radius: 16px;
  box-shadow: 0 8px 36px #0005;
  width: min(360px, 90vw);
  max-height: calc(100dvh - 115px);
  overflow: auto;
}
.panel select {
  display: block;
  width: 100%;
  min-width: 0;
  margin-top: 6px;
  padding: 10px;
  background: #182534;
  color: white;
  border-radius: 8px;
  border: 1px solid #fff3;
}
.panel > * {
  min-width: 0;
}
@media (max-width: 560px), (max-height: 380px) {
  header {
    padding-block: 6px;
  }
  h2,
  .clock {
    font-size: 16px;
  }
  .transport :deep(.q-btn) {
    width: 40px;
    height: 40px;
  }
  .transport .main-action {
    width: 54px;
    height: 54px;
  }
  .main-action :deep(.q-icon) {
    font-size: 32px;
  }
  .tools {
    gap: 0;
  }
  .elapsed {
    gap: 4px;
    font-size: 13px;
  }
  footer {
    padding-bottom: 6px;
  }
}

.tools .volume {
  width: clamp(75px, 9vw, 140px);
  margin-right: 12px;
}
.elapsed {
  margin-right: 10px;
}
.volume + .q-btn {
  margin-left: auto;
}
.thumbnail,
.up-next,
.unlock {
  position: absolute;
  z-index: 3;
  background: #07101ef0;
  border-radius: 12px;
}
.thumbnail {
  bottom: 100%;
  transform: translateX(-50%);
  padding: 6px;
  text-align: center;
  pointer-events: none;
}
.up-next {
  left: var(--gutter);
  bottom: 110px;
  display: flex;
  align-items: center;
  padding: 6px;
}
.up-next button:not(.q-btn) {
  display: flex;
  align-items: center;
  gap: 12px;
  text-align: left;
  background: none;
  border: 0;
  color: white;
  cursor: pointer;
  max-width: min(420px, 60vw);
}
.up-next img {
  width: 86px;
  height: 54px;
  object-fit: cover;
  border-radius: 6px;
}
.unlock {
  top: 20px;
  right: var(--gutter);
}
.panel input {
  --played: 50%;
}
@media (max-width: 720px) {
  .tools {
    flex-wrap: wrap;
    justify-content: center;
  }
  .tools .volume {
    margin-right: 0;
  }
  .volume + .q-btn {
    margin-left: 0;
  }
  .elapsed {
    margin-right: auto;
  }
  .up-next {
    bottom: 145px;
  }
}
@media (max-height: 420px) {
  .up-next {
    bottom: auto;
    top: 8px;
    left: 50%;
    transform: translateX(-50%);
  }
  .native-playback:has(.up-next) header {
    visibility: hidden;
  }
}
</style>
