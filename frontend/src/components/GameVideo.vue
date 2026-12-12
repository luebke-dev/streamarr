<template>
  <div
    v-if="episode || editing"
    ref="target"
    data-move="pip"
    class="pip-target"
    :class="{ preview: !episode }"
    :style="{ ...gamePosition(framePoint), '--pip-size': frameSize / 100 }"
    @pointerdown.prevent="grab"
    @pointermove="move"
    @pointerup="release"
    @pointercancel="release"
    @lostpointercapture="release"
  >
    <q-icon v-if="!episode" name="mdi-picture-in-picture-bottom-right" size="36px" />
  </div>

  <div v-if="visible" class="video-picker">
    <div class="row items-center q-px-md">
      <strong class="col">{{ $t('playPage.gameVideo') }}</strong>
      <q-btn flat round icon="mdi-close" :aria-label="$t('playPage.cancel')" @click="close" />
    </div>
    <div v-if="busy" class="q-pa-md text-center"><q-spinner /></div>
    <p v-else-if="failed" class="q-pa-md">{{ $t('playPage.gameVideoError') }}</p>
    <p v-else-if="!items.length" class="q-pa-md">{{ $t('playPage.gameVideoEmpty') }}</p>
    <q-list v-else>
      <q-item v-for="item in items" :key="item.episode_guid" clickable @click="play(item)">
        <q-item-section>
          <q-item-label>{{ item.show_title || item.media_item?.title }}</q-item-label>
          <q-item-label class="text-grey-4" caption>
            S{{ item.season_number }} E{{ item.episode_number }} · {{ item.media_item?.title }}
          </q-item-label>
        </q-item-section>
        <q-item-section side><q-icon name="mdi-play" /></q-item-section>
      </q-item>
    </q-list>
  </div>
  <div
    v-if="editing || (episode && controlsVisible)"
    class="video-controls game-control-bar"
    data-move="video"
    :style="{
      ...gamePosition(position),
      opacity: editing ? 1 : opacity,
      '--video-key': 42 * scale + 'px',
    }"
    role="group"
    :aria-label="t('playPage.gameVideo')"
  >
    <q-btn
      v-if="skip && !editing"
      class="video-skip"
      dense
      no-caps
      :label="skip[0]"
      @click="skipToPosition(skip[1])"
    />
    <q-btn
      flat
      dense
      :disable="busy || !navigation.hasPreviousEpisode.value"
      icon="mdi-skip-previous"
      :aria-label="t('player.previousEpisode')"
      @click="changeEpisode('previous')"
    />
    <q-btn
      flat
      dense
      :disable="waiting"
      icon="mdi-rewind-10"
      aria-label="−10 s"
      @click="player.seek(-10, true)"
    />
    <q-btn
      round
      dense
      unelevated
      class="play-video"
      :disable="waiting"
      :loading="busy"
      :icon="paused ? 'mdi-play' : 'mdi-pause'"
      :aria-label="t(paused ? 'player.play' : 'player.pause')"
      @click="player.setPaused(!paused)"
    />
    <q-btn
      flat
      dense
      :disable="waiting"
      icon="mdi-fast-forward-10"
      aria-label="+10 s"
      @click="player.seek(10, true)"
    />
    <q-btn
      flat
      dense
      :disable="busy || !navigation.hasNextEpisode.value"
      icon="mdi-skip-next"
      :aria-label="t('player.nextEpisode')"
      @click="changeEpisode('next')"
    />
    <q-btn
      flat
      dense
      class="sound"
      :icon="muted ? 'mdi-volume-off' : 'mdi-volume-high'"
      :aria-label="t(muted ? 'player.unmute' : 'player.mute')"
      :aria-pressed="muted"
      @click="configure('muted')"
    />
    <q-btn
      flat
      dense
      :icon="large ? 'mdi-arrow-collapse' : 'mdi-arrow-expand'"
      :aria-label="t('playPage.pipSize')"
      :aria-pressed="large"
      @click="configure('large')"
    />
    <q-btn flat dense icon="mdi-close" :aria-label="t('common.close')" @click="close()" />
  </div>
</template>
<script setup>
import { ref, computed, watch, onBeforeUnmount } from 'vue'
import { getContinueWatching, saveViewingHistory } from 'src/services/mediaComponentsService'
import {
  startPlayback,
  stopStreaming,
  getDirectFileUrl,
  getPlaylistUrl,
} from 'src/composables/usePlay'
import { useNativePlayback } from 'src/composables/useNativePlayback'
import { transcodeResolution, DEFAULT_TRANSCODE_OPTIONS } from 'src/composables/usePlayerControls'

import { useEpisodeNavigation } from 'src/composables/useEpisodeNavigation'
import { gameDrag, gamePosition } from 'src/composables/useGameLayout'
import { useSkipMarkers } from 'src/composables/useSkipMarkers'
import { getNativePlayer } from 'src/services/nativePlayer'
import { useAuthStore } from 'src/stores/auth'
import { useI18n } from 'vue-i18n'

const emit = defineEmits(['frame'])
const props = defineProps({
  frame: Object,
  editing: Boolean,
  position: Object,
  opacity: { type: Number, default: 1 },
  scale: { type: Number, default: 1 },
})
const controlsVisible = ref(true)
const muted = ref(false)
const frameSize = computed(() => props.frame?.size ?? 100)
const large = computed(() => frameSize.value > 100)
const { t } = useI18n()
const auth = useAuthStore()
const visible = ref(false)
const busy = ref(false)
const failed = ref(false)
const items = ref([])
let generation = 0
let current = null
const episode = ref(null)
const navigation = useEpisodeNavigation({ uuid: episode, contentType: ref('episode') })
const player = useNativePlayback({
  onBack: close,
  onProgress: report,
  onSeek: restart,
})

const target = ref(null)
const location = ref(null)
const framePoint = computed(() => location.value ?? { x: props.frame?.x, y: props.frame?.y })
let drag = null

function grab(e) {
  if (drag) return
  e.currentTarget.setPointerCapture(e.pointerId)
  drag = { id: e.pointerId, x: e.clientX, y: e.clientY, point: gameDrag(e.currentTarget, e) }
}
function move(e) {
  if (drag?.id !== e.pointerId) return
  if (!drag.moved && Math.hypot(e.clientX - drag.x, e.clientY - drag.y) < 6) return
  drag.moved = true
  location.value = drag.point(e)
}
function release(e) {
  if (drag?.id !== e.pointerId) return
  if (drag.moved && e.type === 'pointerup') emit('frame', { ...props.frame, ...location.value })
  if (!drag.moved && e.type === 'pointerup') controlsVisible.value = !controlsVisible.value
  location.value = null
  drag = null
}

// Keep the decoder aligned with the transparent touch target. Only the
// WebRTC fallback paints the game inside the WebView and needs a cutout.
function placeVideo() {
  const el = target.value
  if (!el || !episode.value) return
  const box = el.getBoundingClientRect()
  if (!box.width || !box.height) return
  const bounds = {
    x: box.left / innerWidth,
    y: box.top / innerHeight,
    width: box.width / innerWidth,
    height: box.height / innerHeight,
  }
  getNativePlayer()
    ?.playbackExtras?.({ itemGuid: episode.value, bounds })
    .catch(() => {})
  const video = el.parentElement?.querySelector('.stream-video')
  if (!video) return
  const rect = video.getBoundingClientRect()
  const x = box.left - rect.left + 'px',
    y = box.top - rect.top + 'px'
  const r = box.right - rect.left + 'px',
    b = box.bottom - rect.top + 'px'
  video.style.clipPath =
    'polygon(evenodd,0 0,100% 0,100% 100%,0 100%,0 0,' +
    [x + ' ' + y, r + ' ' + y, r + ' ' + b, x + ' ' + b, x + ' ' + y].join(',') +
    ')'
}
watch([framePoint, episode, frameSize], placeVideo, { flush: 'post' })
watch(
  target,
  (el, _, cleanup) => {
    if (!el) return
    const video = el.parentElement?.querySelector('.stream-video')
    const observer = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(placeVideo)
    observer?.observe(el.parentElement)
    cleanup(() => {
      observer?.disconnect()
      if (video) video.style.clipPath = ''
      drag = null
    })
  },
  { flush: 'post' },
)

const paused = computed(() => player.state.value.paused)
const waiting = computed(() => !player.state.value.loaded || busy.value)
async function configure(key) {
  if (key === 'large') {
    emit('frame', { ...props.frame, size: large.value ? 100 : 150 })
    return
  }
  const setting = muted
  const next = !setting.value
  const itemGuid = episode.value
  try {
    await getNativePlayer().playbackExtras({ itemGuid, [key]: next })
    if (episode.value === itemGuid) setting.value = next
  } catch {
    // The native surface may have closed while dispatching the control.
  }
}

function changeEpisode(action) {
  if (!current || busy.value || !['next', 'previous'].includes(action)) return
  const target =
    action === 'next' ? navigation.nextEpisodeData.value : navigation.previousEpisodeData.value
  if (!target?.guid) return
  report(player.state.value.position, duration.value)
  return play({
    episode_guid: target.guid,
    show_title: current.item.show_title,
    media_item: target,
    duration_seconds: target.duration,
    progress_seconds: 0,
  })
}

async function updateNavigation(guid) {
  episode.value = guid
  navigation.resetEpisodeNavigation()
  await navigation.checkEpisodeNavigation()
}
const markers = ref(null)
const prefs = ref({})
const duration = computed(() => player.state.value.duration || 0)
const { showSkipIntro, activeIntroMarker, showSkipCredits, showSkipOutro, skipToPosition } =
  useSkipMarkers({
    markers,
    playbackPrefs: prefs,
    transcodeStartPosition: ref(0),
    streamPosition: computed(() => player.state.value.position || 0),
    videoDuration: duration,
    onSkip: (seconds) => {
      if (!current || !player.state.value.loaded || busy.value) return
      if (seconds >= duration.value) finish()
      else player.seek(seconds)
    },
  })

const skip = computed(() => {
  if (waiting.value) return null
  if (showSkipIntro.value) return [t('player.skipIntro'), activeIntroMarker.value.end]
  if (showSkipCredits.value) return [t('player.skipCredits'), duration.value]
  if (showSkipOutro.value) return [t('player.skipOutro'), markers.value.outro_end]
  return null
})

function finish() {
  close(duration.value)
}

function restart(seconds, paused) {
  if (!current || busy.value) return
  return play({ ...current.item, progress_seconds: seconds }, paused)
}

function report(position, duration) {
  if (!current || !player.state.value.loaded || !position || !duration) return
  saveViewingHistory({
    content_type: 'episode',
    content_guid: current.guid,
    progress_seconds: Math.floor(position),
    duration_seconds: Math.floor(duration),
    progress_percentage: Math.min(100, (position * 100) / duration),
  }).catch(() => {})
}

function endSession(stream) {
  if (stream?.session_id && stream.token) {
    return stopStreaming(stream.session_id, stream.token, false).catch(() => {})
  }
}

function close(endPosition) {
  generation++
  visible.value = busy.value = false
  if (!current) return
  const { position, duration } = player.state.value
  report(typeof endPosition === 'number' ? endPosition : position, duration)
  const { stream } = current
  current = null
  episode.value = null
  location.value = null
  muted.value = false
  controlsVisible.value = true
  markers.value = null
  player.stop()
  endSession(stream)
}

function fail() {
  close()
  visible.value = failed.value = true
}

async function toggle() {
  if (current) {
    controlsVisible.value = !controlsVisible.value
    return
  }
  if (visible.value) return close()
  const id = ++generation
  visible.value = busy.value = true
  failed.value = false
  try {
    const data = await getContinueWatching({ content_type: 'episode' })
    if (generation === id) items.value = (data.items || data).filter((item) => item.episode_guid)
  } catch {
    if (generation === id) fail()
  } finally {
    if (generation === id) busy.value = false
  }
}

async function play(item, paused = false) {
  if (busy.value) return
  busy.value = true
  const id = ++generation
  const guid = item.episode_guid
  try {
    if (current) {
      if (guid !== current.guid) await player.setPaused(true)
      await endSession(current.stream)
      markers.value = null
    } else {
      await player.subscribe()
      prefs.value = await auth.fetchPlaybackPreferences().catch(() => ({}))
    }
    if (id !== generation) return
    const stream = await startPlayback(guid, {
      start_position: item.progress_seconds,
      ...DEFAULT_TRANSCODE_OPTIONS,
      resolution: transcodeResolution(480),
      client_max_resolution: '480p',
      supported_video_codecs: ['h264'],
      supported_audio_codecs: ['aac'],
    })
    if (id !== generation) return endSession(stream)
    if (!stream.token || (!stream.direct_play && !stream.session_id)) {
      endSession(stream)
      return fail()
    }
    current = { guid, stream, item }
    await player.open({
      gameOverlay: true,
      startPaused: paused,
      itemGuid: guid,
      title: item.show_title || item.media_item?.title,
      url: stream.direct_play
        ? getDirectFileUrl(stream.token)
        : getPlaylistUrl(stream.session_id, stream.token),
      headers: { Authorization: 'Bearer ' + stream.token },
      isTranscode: !stream.direct_play,
      mediaDuration: stream.duration || item.duration_seconds,
      startPosition: item.progress_seconds,
      streamOffset: stream.direct_play ? 0 : stream.start_position || 0,
    })
    if (generation === id) {
      visible.value = busy.value = false
      markers.value = stream.markers || null
      if (episode.value !== guid) void updateNavigation(guid)
    }
  } catch {
    if (generation === id) fail()
  }
}

watch(player.state, (state) => {
  if (!current) return
  if (state.error) fail()
  else if (state.ended) finish()
})
onBeforeUnmount(close)
defineExpose({ toggle, close, visible })
</script>
<style scoped>
.pip-target {
  position: absolute;
  z-index: 1;
  top: min(48px, 12%);
  right: min(18px, 4%);
  width: min(calc(224px * var(--pip-size)), 90cqw, 140cqh);
  aspect-ratio: 16/9;
  touch-action: none;
  user-select: none;
}
.pip-target.preview {
  display: grid;
  place-items: center;
  color: white;
  background: var(--game-glass);
}
.video-controls {
  position: absolute;
  z-index: 8;
  bottom: max(64px, 16%);
  left: 50%;
  transform: translateX(-50%);
  display: flex;
  align-items: center;
  touch-action: none;
}
.video-controls .q-btn {
  min-width: min(11vw, max(34px, var(--video-key)));
  min-height: max(34px, var(--video-key));
  font-size: 15px;
}
.video-controls .play-video {
  background: var(--game-active);
}
.video-controls .sound {
  border-left: 1px solid #ffffff45;
}
.video-controls .video-skip {
  position: absolute;
  bottom: calc(100% + 6px);
  right: 0;
  background: var(--game-panel);
  border-radius: 20px;
  padding-inline: 14px;
}
.video-picker {
  position: absolute;
  z-index: 24;
  top: 54px;
  right: max(16px, env(safe-area-inset-right));
  width: min(340px, 85vw);
  max-height: calc(100% - 72px);
  overflow: auto;
  background: #101a29f7;
  color: white;
  border-radius: 16px;
  box-shadow: 0 6px 24px #0006;
  touch-action: pan-y;
}
</style>
