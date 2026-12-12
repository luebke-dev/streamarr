<template>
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
import { useSkipMarkers } from 'src/composables/useSkipMarkers'
import { getNativePlayer } from 'src/services/nativePlayer'
import { useAuthStore } from 'src/stores/auth'
import { useI18n } from 'vue-i18n'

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
  onAction: changeEpisode,
})

function changeEpisode({ action }) {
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
  if (episode.value !== guid) return
  getNativePlayer()
    ?.playbackExtras?.({
      itemGuid: guid,
      previous: !!navigation.previousEpisodeData.value?.guid,
      next: !!navigation.nextEpisodeData.value?.guid,
    })
    .catch(() => {})
}
const markers = ref(null)
const prefs = ref({})
const duration = computed(() => player.state.value.duration || 0)
const { showSkipIntro, activeIntroMarker, showSkipCredits, showSkipOutro } = useSkipMarkers({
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

watch([showSkipIntro, showSkipOutro, showSkipCredits, () => player.state.value.loaded], () => {
  if (!current || !player.state.value.loaded) return
  const action = showSkipIntro.value
    ? [t('player.skipIntro'), activeIntroMarker.value.end]
    : showSkipCredits.value
      ? [t('player.skipCredits'), duration.value]
      : showSkipOutro.value
        ? [t('player.skipOutro'), markers.value.outro_end]
        : ['', 0]
  getNativePlayer()
    ?.skipAction?.(...action)
    .catch(() => {})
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
  markers.value = null
  player.stop()
  endSession(stream)
}

function fail() {
  close()
  visible.value = failed.value = true
}

async function toggle() {
  if (visible.value || current) return close()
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
