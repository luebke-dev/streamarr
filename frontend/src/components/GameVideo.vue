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
import { ref, watch, onBeforeUnmount } from 'vue'
import { getContinueWatching, saveViewingHistory } from 'src/services/mediaComponentsService'
import {
  startPlayback,
  stopStreaming,
  getDirectFileUrl,
  getPlaylistUrl,
} from 'src/composables/usePlay'
import { useNativePlayback } from 'src/composables/useNativePlayback'
import { transcodeResolution, DEFAULT_TRANSCODE_OPTIONS } from 'src/composables/usePlayerControls'

const visible = ref(false)
const busy = ref(false)
const failed = ref(false)
const items = ref([])
let generation = 0
let current = null
const player = useNativePlayback({ onBack: close, onProgress: report })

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
    stopStreaming(stream.session_id, stream.token, false).catch(() => {})
  }
}

function close() {
  generation++
  visible.value = busy.value = false
  if (!current) return
  const { position, duration } = player.state.value
  report(position, duration)
  const { stream } = current
  current = null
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

async function play(item) {
  if (busy.value) return
  busy.value = true
  const id = ++generation
  const guid = item.episode_guid
  try {
    await player.subscribe()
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
    current = { guid, stream }
    await player.open({
      gameOverlay: true,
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
    if (generation === id) visible.value = busy.value = false
  } catch {
    if (generation === id) fail()
  }
}

watch(player.state, (state) => {
  if (!current) return
  if (state.error) fail()
  else if (state.ended) close()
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
