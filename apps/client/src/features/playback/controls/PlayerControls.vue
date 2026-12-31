<template>
  <div
    ref="root"
    class="player-controls"
    :class="{ 'pad-navigation': navigating, 'pad-panel': panel }"
    @pointerdown.capture="resetPad"
  >
    <SkipOverlay
      v-if="skip?.[0] && !busy && !panel && preview === null"
      :label="skip[0]"
      @skip="emit('skip', skip[1])"
    />
    <div
      v-if="nextUp && !panel && !busy && remaining > 0 && remaining <= 15 && preview === null"
      class="up-next"
    >
      <button type="button" @click="emit('next')">
        <img
          v-if="nextUp.nextImage"
          :src="nextUp.nextImage"
          alt=""
          @error="$event.target.hidden = true"
        />
        <span>{{ $t(labels.next) }} · {{ remaining }} s<br />{{ nextUp.nextTitle }}</span>
      </button>
      <q-btn
        flat
        round
        icon="mdi-close"
        :aria-label="$t('common.cancel')"
        @click="emit('cancel-next')"
      />
    </div>

    <div
      class="player-controls__inner"
      @click.self="$emit('background', $event)"
      @keydown.esc="escapePanel"
    >
      <header>
        <q-btn
          flat
          round
          icon="mdi-arrow-left"
          data-test="player-back"
          :aria-label="$t('common.back')"
          :title="$t('common.back')"
          @click="$emit('close')"
        />
        <div class="heading">
          <h2>{{ title }}</h2>
          <div v-if="subtitle && subtitle !== title">{{ subtitle }}</div>
        </div>
        <slot name="window-control" />
        <time class="clock" :title="endTime && $t('player.endsAt', { time: endTime })">{{
          clock
        }}</time>
      </header>

      <div v-if="busy" class="loading" role="status"><span aria-hidden="true" />{{ busy }}</div>
      <div v-else class="transport">
        <q-btn
          v-if="showNavigation || hasPrevious || hasNext"
          :disable="!hasPrevious"
          flat
          round
          icon="mdi-skip-previous"
          :aria-label="$t(labels.previous)"
          :title="$t(labels.previous)"
          @click="hasPrevious && $emit('previous')"
        >
          <slot name="previous-tooltip" :label="$t(labels.previous)" />
        </q-btn>
        <q-btn
          flat
          dense
          icon="mdi-rewind-10"
          :aria-label="'-10 s'"
          data-test="player-back-10"
          @click="$emit('seek', -10)"
        />
        <q-btn
          flat
          dense
          class="main-action"
          data-tv-default
          :icon="isPaused ? 'mdi-play' : 'mdi-pause'"
          :aria-label="$t(isPaused ? 'common.play' : 'common.pause')"
          data-test="player-toggle-pause"
          @click="$emit('toggle-pause')"
        />
        <q-btn
          flat
          dense
          icon="mdi-fast-forward-10"
          :aria-label="'+10 s'"
          data-test="player-forward-10"
          @click="$emit('seek', 10)"
        />
        <q-btn
          v-if="showNavigation || hasPrevious || hasNext"
          :disable="!hasNext"
          flat
          round
          icon="mdi-skip-next"
          :aria-label="$t(labels.next)"
          :title="$t(labels.next)"
          @click="hasNext && $emit('next')"
        >
          <slot name="next-tooltip" :label="$t(labels.next)" />
        </q-btn>
      </div>

      <footer>
        <PlayerTracks
          v-if="tracks"
          :hidden="panel !== 'tracks'"
          :tracks="tracks"
          @select-audio="$emit('select-audio', $event)"
          @select-subtitle="$emit('select-subtitle', $event)"
        />
        <div v-if="panel === 'chapters'" class="panel chapter-list">
          <strong>{{
            $t(
              chapters.length
                ? 'playPage.nativePlayback.chapters'
                : 'playPage.nativePlayback.intervals',
            )
          }}</strong>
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
        <slot name="panels" />
        <div class="seek-track">
          <input
            type="range"
            :style="{
              '--buffered': bufferedEnd,
              '--played':
                (duration > 0 ? Math.min(100, (displayPosition / duration) * 100) : 0) + '%',
            }"
            data-test="player-progress"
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
            @keydown.stop="$emit('activity')"
          />
          <SeekMarkers :duration="duration" :ticks="ticks" :regions="regions" />
        </div>
        <div
          v-if="thumbnailTime !== null && !panel"
          class="thumbnail"
          :style="{ left: thumbnailLeft }"
        >
          <div v-if="thumbnail" :style="thumbnail" />
          <span>{{ describe(thumbnailTime, $t) }}</span>
          {{ formatTime(thumbnailTime) }}
        </div>
        <div class="tools">
          <div class="elapsed">
            <time>{{ formatTime(displayPosition) }}</time>
            <span>/</span>
            <time>{{ duration > 0 ? formatTime(duration) : '--:--' }}</time>
          </div>

          <template v-if="volume != null">
            <q-btn
              flat
              round
              :icon="muted || !volume ? 'mdi-volume-off' : 'mdi-volume-high'"
              :aria-label="$t(muted || !volume ? 'player.unmute' : 'player.mute')"
              @click="$emit('toggle-mute')"
            />
            <input
              class="volume"
              type="range"
              :aria-label="$t('playPage.nativePlayback.volume')"
              :title="volume + '%'"
              min="0"
              max="100"
              :value="muted ? 0 : volume"
              :style="{ '--played': (muted ? 0 : volume) + '%' }"
              @input="$emit('volume-change', $event.target.valueAsNumber)"
            />
          </template>
          <div class="tools-end">
            <slot name="tools-before" />
            <q-btn
              v-if="canParty"
              flat
              round
              icon="mdi-account-group"
              :aria-label="$t('party.title')"
              :title="$t('party.title')"
              :class="{ active: inParty }"
              @click="$emit('party')"
            />
            <q-btn
              v-if="tracks"
              flat
              round
              icon="mdi-subtitles"
              data-test="player-track-menu"
              :aria-expanded="panel === 'tracks'"
              :aria-label="$t('player.audioTrack') + ' & ' + $t('player.subtitles')"
              :title="$t('player.audioTrack') + ' & ' + $t('player.subtitles')"
              @click="toggle('tracks')"
            />

            <slot />
            <q-btn
              flat
              round
              :icon="fullscreen ? 'mdi-fullscreen-exit' : 'mdi-fullscreen'"
              data-test="player-fullscreen"
              :aria-label="$t(fullscreen ? 'player.exitFullscreen' : 'player.fullscreen')"
              :title="$t(fullscreen ? 'player.exitFullscreen' : 'player.fullscreen')"
              @click="$emit('toggle-fullscreen')"
            />
          </div>
        </div>
      </footer>
    </div>
  </div>
</template>

<script setup>
import { computed, ref, watch } from 'vue'
import { useInterval } from 'src/shared/composables/useInterval'
import { formatEndTime, formatTime } from 'src/shared/composables/useMediaFormatters'
import PlayerTracks from './PlayerTracks.vue'
import SkipOverlay from '../markers/SkipOverlay.vue'
import SeekMarkers from './SeekMarkers.vue'
import { useSeekTimeline } from './useSeekTimeline'
import { usePlayerPad } from './usePlayerPad'
import { trickplayFrame } from './trickplayFrame'
import { useTrickplayThumbnail } from './useTrickplayThumbnail'

const props = defineProps({
  title: String,
  subtitle: String,
  isPaused: Boolean,
  busy: String,
  position: { type: Number, default: 0 },
  duration: { type: Number, default: 0 },
  bufferedUntil: Number,
  itemGuid: String,
  offline: Boolean,
  markers: Array,
  embeddedChapters: Array,
  trickplay: Object,
  nextUp: Object,
  skip: Array,
  showNavigation: Boolean,
  playlist: Boolean,
  hasPrevious: Boolean,
  hasNext: Boolean,
  volume: Number,
  muted: Boolean,
  canParty: Boolean,
  inParty: Boolean,
  tracks: Object,
  nativePlayer: Boolean,
  padEnabled: Boolean,
  controlsVisible: Boolean,
  fullscreen: Boolean,
  rate: { type: Number, default: 1 },
})
const emit = defineEmits([
  'close',
  'background',
  'dismiss',
  'activity',
  'toggle-pause',
  'previous',
  'next',
  'cancel-next',
  'seek',
  'seek-to',
  'skip',
  'toggle-mute',
  'party',
  'select-audio',
  'select-subtitle',
  'volume-change',
  'toggle-fullscreen',
])

const root = ref(null)
const locked = defineModel('locked', { type: Boolean, default: false })
const panel = defineModel('panel', { type: String, default: '' })
function toggle(name) {
  panel.value = panel.value === name ? '' : name
  emit('activity')
}
function chooseChapter(seconds) {
  panel.value = ''
  emit('seek-to', seconds)
}
function escapePanel(event) {
  if (panel.value || navigating.value || scrubbing.value) {
    event.preventDefault()
    event.stopPropagation()
    resetPad()
  }
  emit('dismiss')
}
const now = ref(Date.now())
useInterval(
  () => {
    now.value = Date.now()
  },
  1000,
  { immediate: true },
)
const clock = computed(() => formatEndTime(0, undefined, now.value))
const endTime = computed(() =>
  props.duration > 0
    ? formatEndTime((props.duration - props.position) / props.rate, undefined, now.value)
    : '',
)
const remaining = computed(() => Math.ceil(props.duration - props.position))

const { chapters, regions, ticks, describe } = useSeekTimeline(
  props,
  () => props.duration,
  () => props.embeddedChapters || [],
)
const timeline = computed(() => {
  if (chapters.value.length) return chapters.value
  const interval = Math.max(60, Math.ceil(props.duration / 1200) * 60)
  return Array.from({ length: Math.ceil(props.duration / interval) }, (_, i) => ({
    start_seconds: i * interval,
  }))
})

// Both players expose absolute times here, including when a transcode starts mid-file.
const preview = defineModel('preview', { type: Number, default: null })
const labels = computed(() =>
  props.playlist
    ? { previous: 'player.previousItem', next: 'player.nextItem' }
    : { previous: 'player.previousEpisode', next: 'player.nextEpisode' },
)
const { navigating, scrubbing, resetPad } = usePlayerPad({
  root,
  labels,
  props,
  emit,
  locked,
  panel,
  preview,
  toggle,
})
const loaded = computed(() => !props.busy)
const displayPosition = computed(() => Math.max(0, preview.value ?? props.position))
const bufferedEnd = computed(() => {
  const end = props.bufferedUntil
  if (!(props.duration > 0) || !Number.isFinite(end) || end <= props.position) return '0%'
  return Math.min(100, (100 * end) / props.duration) + '%'
})
function commitPosition(event) {
  const target = event.target.valueAsNumber
  preview.value = null
  emit('activity')
  if (loaded.value && props.duration > 0 && Number.isFinite(target)) emit('seek-to', target)
}
const hoverTime = ref(null)
const hoverLeft = ref('50%')
const thumbnailTime = computed(() => (scrubbing.value ? preview.value : hoverTime.value))
const thumbnail = useTrickplayThumbnail(props, thumbnailTime)
const thumbnailLeft = computed(() => {
  if (!scrubbing.value) return hoverLeft.value
  return 'clamp(92px, ' + (100 * displayPosition.value) / props.duration + '%, 100% - 92px)'
})
watch([() => props.itemGuid, () => props.busy], () => {
  hoverTime.value = preview.value = null
  resetPad()
})
function hoverTimeline(event) {
  if (!props.duration || !loaded.value) return
  const rect = event.currentTarget.getBoundingClientRect()
  if (!rect.width) return
  const fraction = Math.max(0, Math.min(1, (event.clientX - rect.left) / rect.width))
  hoverTime.value = fraction * props.duration
  hoverLeft.value = `clamp(92px, ${event.clientX - rect.left}px + var(--gutter), 100% - 92px)`
}
</script>

<style scoped>
.player-controls {
  position: absolute;
  inset: 0;
  pointer-events: none;
  color: white;
  font-variant-numeric: tabular-nums;
  --gutter: clamp(16px, 2vw, 48px);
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
.player-controls.pad-navigation :deep(:focus),
.player-controls :deep(:focus-visible) {
  outline: 2px solid #88ceff;
  outline-offset: 2px;
}
.player-controls__inner {
  position: absolute;
  inset: 0;
  display: grid;
  pointer-events: auto;
  grid-template-rows: auto 1fr auto;
  grid-template-columns: minmax(0, 1fr);
  background: linear-gradient(#030910cc, #0002 30%, #0002 60%, #030910ed);
  transition: opacity 0.2s;
}
.controls-hidden .player-controls__inner {
  opacity: 0;
  pointer-events: none;
}
header,
.tools,
.tools-end,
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
.tools-end {
  margin-left: auto;
}
.tools,
.tools-end {
  gap: 6px;
}
.elapsed {
  margin-right: 10px;
  font-size: 16px;
  gap: 8px;
}
.elapsed > :not(:first-child) {
  color: #ffffffbd;
}
.tools :deep(.active),
.tools :deep([aria-expanded='true']) {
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
.player-controls :deep(:where(input[type='range'])) {
  display: block;
  appearance: none;
  width: 100%;
  margin: 0;
  height: 32px;
  cursor: pointer;
  background: linear-gradient(to right, #2997ff var(--played), #ffffff42 var(--played)) center /
    100% 5px no-repeat;
}
.player-controls :deep(input::-webkit-slider-thumb) {
  appearance: none;
  width: 15px;
  height: 15px;
  border-radius: 50%;
  background: white;
  box-shadow: 0 1px 6px #0007;
}
.player-controls :deep(input::-moz-range-thumb) {
  width: 15px;
  height: 15px;
  border-radius: 50%;
  border: none;
  background: white;
  box-shadow: 0 1px 6px #0007;
}
.player-controls :deep(.panel) {
  z-index: 4;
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
.player-controls :deep(.panel[hidden]) {
  display: none;
}
.player-controls :deep(.panel select) {
  /* WebKitGTK paints the native field over our background using the system palette. */
  color-scheme: dark;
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
.player-controls :deep(.panel > *) {
  min-width: 0;
}

.pad-panel:has(.player-legend) :deep(.panel) {
  max-height: calc(100dvh - clamp(254px, 14vh + 165px, 320px));
}

@media (max-width: 560px), (max-height: 480px) {
  header {
    padding-block: 6px;
    gap: 6px;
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
  .tools,
  .tools-end {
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
.thumbnail,
.up-next {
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
  pointer-events: auto;
  left: var(--gutter);
  bottom: 110px;
  display: flex;
  align-items: center;
  padding: 6px;
}
.up-next button:not(.q-btn) span {
  overflow: hidden;
  text-overflow: ellipsis;
  display: -webkit-box;
  -webkit-line-clamp: 3;
  -webkit-box-orient: vertical;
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

/* Let the title use its own row before the action bar could crowd it out. */
@media (max-width: 560px) {
  header {
    display: grid;
    grid-template-columns: auto minmax(0, 1fr) auto;
    row-gap: 2px;
  }
  header :deep(.media-actions) {
    grid-row: 2;
    grid-column: 1 / -1;
    justify-content: space-evenly;
  }
}
@media (max-width: 720px) {
  .tools {
    flex-wrap: wrap;
  }
  .tools-end {
    gap: 0;
    justify-content: space-between;
    flex: 1 0 100%;
  }
  .tools-end :deep(.q-btn) {
    min-width: 0;
    flex: 0 1 44px;
    padding-inline: 0;
  }
  .player-controls :deep(.panel) {
    max-height: calc(100dvh - 150px);
  }
  .tools .volume {
    margin-right: 0;
  }
  .elapsed {
    margin-right: auto;
  }
  .up-next {
    bottom: 138px;
  }
  .player-controls:has(.skip-overlay) .up-next {
    bottom: 182px;
  }
}
@media (max-height: 420px) {
  .pad-panel:has(.player-legend) :deep(.panel) {
    max-height: calc(100dvh - 204px);
  }
  .player-controls .up-next,
  .player-controls:has(.skip-overlay) .up-next {
    bottom: auto;
    top: 8px;
    left: 50%;
    transform: translateX(-50%);
  }
  .player-controls:has(.up-next) header {
    visibility: hidden;
  }
}
</style>
