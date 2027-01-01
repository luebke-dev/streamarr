<template>
  <div
    v-if="browser || episode || editing"
    v-show="episode || editing"
    ref="target"
    :data-move="split ? undefined : 'pip'"
    class="pip-target"
    :class="{ split, preview: !episode || (desktop && !embedded), desktop, embedded }"
    :style="split ? {} : { ...gamePosition(framePoint), '--pip-size': frameSize / 100 }"
    @pointerdown.prevent="grab"
    @pointermove="move"
    @pointerup="release"
    @pointercancel="release"
    @lostpointercapture="release"
  >
    <div
      v-if="browser"
      v-show="episode"
      ref="webHost"
      class="browser-pip"
      :style="{ opacity: videoOpacity }"
    ></div>
    <output v-if="volumeGesture" class="swipe-level"
      ><q-icon name="mdi-volume-high" /> {{ levels.pipVideoVolume }}%</output
    >
    <q-icon
      v-if="!episode || (desktop && !embedded)"
      name="mdi-picture-in-picture-bottom-right"
      size="36px"
    />
  </div>

  <div
    v-if="pendingVideo"
    class="video-preparation"
    @pointerdown.self.stop="dismiss"
    @keydown.esc.stop="dismiss"
  >
    <div class="mini-video" role="dialog" :aria-label="t('playPage.gameVideo')">
      <PlayStatusScreen
        v-bind="preparation"
        :content-info="pendingVideo.item.media_item || pendingVideo.item"
        :content-type="pendingVideo.item.movie_guid ? 'movie' : 'episode'"
        @back="dismiss"
        @retry="resumeVideo"
        @accept-quality="acceptQuality"
      />
      <q-btn
        class="absolute-top-right"
        flat
        round
        icon="mdi-close"
        :aria-label="t('common.close')"
        @click="dismiss"
      />
    </div>
  </div>
  <GameMediaPicker
    ref="picker"
    v-else-if="visible"
    :history="items"
    :busy="busy"
    :failed="failed"
    :current-device-id="auth.deviceId"
    :device="remote.targetDevice"
    @target="selectDevice"
    @play="playSelection"
    @dismiss="dismiss"
  />
  <Teleport :to="dock || 'body'" :disabled="!dock">
    <div
      v-if="!editing && !remoteDock && !episode && !music && suggestions.length"
      class="remote-suggestions"
    >
      <q-btn
        v-for="device in suggestions"
        :key="device.device_id"
        flat
        dense
        no-caps
        icon="mdi-remote-tv"
        @click="selectDevice(device)"
      >
        <span class="ellipsis"
          >{{ device.name || device.browser || device.platform }} ·
          {{ device.current_media_title }}</span
        >
      </q-btn>
    </div>
    <template v-if="remoteDock">
      <div class="now-playing" aria-live="polite">
        <strong class="ellipsis">{{
          remoteDock.name || remoteDock.browser || remoteDock.platform
        }}</strong>
        <span class="ellipsis">{{
          commandFailed
            ? t('remoteControl.commandFailed')
            : !online
              ? t(
                  remote.targetSessionLoading
                    ? 'remoteControl.loadingSession'
                    : 'remoteControl.sessionUnavailable',
                )
              : remoteMedia?.media_title ||
                remoteDock.current_media_title ||
                t('remoteControl.sessionReady')
        }}</span>
      </div>
      <div v-if="remoteVolume && supported('volume')" class="pip-progress">
        <input
          type="range"
          min="0"
          max="100"
          :value="receiverVolume == null ? 50 : Math.round(receiverVolume * 100)"
          :aria-label="t('remoteControl.volume')"
          @change="send('volume', { level: $event.target.valueAsNumber / 100 })"
        />
      </div>
      <div v-else-if="remoteMedia?.duration_seconds > 0" class="pip-progress">
        <span>{{ formatTime(remoteMedia.position_seconds || 0) }}</span>
        <input
          type="range"
          min="0"
          :max="remoteMedia.duration_seconds"
          :value="remoteMedia.position_seconds || 0"
          :aria-label="t('playPage.gameSeek')"
          :disabled="!supported('seek')"
          @change="send('seek', { position: $event.target.valueAsNumber })"
        />
        <span>{{ formatTime(remoteMedia.duration_seconds) }}</span>
      </div>
      <div class="video-controls" :style="{ '--video-key': 42 * scale + 'px' }">
        <q-btn
          v-for="[key, command, icon, label] in remoteKeys"
          :key="key"
          flat
          dense
          :disable="!supported(command || remoteToggle) || !remoteMedia?.media_guid"
          :icon="icon || (remoteToggle === 'pause' ? 'mdi-pause' : 'mdi-play')"
          :aria-label="
            t(
              'remoteControl.' +
                (label || (remoteToggle === 'pause' ? 'pauseCommand' : 'playCommand')),
            )
          "
          @click="remoteAction(key)"
        />
        <q-btn
          v-if="supported('volume')"
          flat
          dense
          icon="mdi-volume-high"
          :aria-label="t('remoteControl.volume')"
          :aria-pressed="remoteVolume"
          @click="remoteVolume = !remoteVolume"
        />
        <q-btn
          flat
          dense
          icon="mdi-close"
          :aria-label="t('remoteControl.disconnect')"
          @click="selectDevice(null)"
        />
      </div>
    </template>
    <div
      v-if="!remoteDock && !editing && nowPlaying.title"
      class="now-playing"
      aria-live="polite"
      :title="[nowPlaying.title, nowPlaying.detail].filter(Boolean).join(' · ')"
    >
      <img
        v-if="cover"
        :key="cover"
        :src="cover"
        alt=""
        class="album-art"
        :class="{ portrait: !music }"
        @error="$event.target.hidden = true"
      />
      <strong class="ellipsis">{{ nowPlaying.title }}</strong>
      <span v-if="nowPlaying.detail" class="ellipsis">{{ nowPlaying.detail }}</span>
    </div>
    <div v-if="!remoteDock && !editing && total > 0 && (episode || music)" class="pip-progress">
      <span>{{ formatTime(position) }}</span>
      <input
        type="range"
        min="0"
        :max="Math.floor(total)"
        step="1"
        :value="Math.floor(position)"
        :aria-label="t('playPage.gameSeek')"
        @change="seekTo($event.target.valueAsNumber)"
      />
      <span>−{{ formatTime(Math.max(0, total - position)) }}</span>
    </div>
    <div
      v-if="!remoteDock && music && !editing"
      class="video-controls"
      :style="{ '--video-key': 42 * scale + 'px' }"
    >
      <q-btn
        flat
        dense
        icon="mdi-skip-previous"
        :disable="!music.hasPrevious"
        :aria-label="t('playPage.previousSong')"
        @click="music.previous()"
      />
      <q-btn
        round
        dense
        class="play-video"
        :loading="music.isLoading"
        :icon="music.isPlaying ? 'mdi-pause' : 'mdi-play'"
        :aria-label="t(music.isPlaying ? 'player.pause' : 'player.play')"
        @click="music.togglePlay()"
      />
      <q-btn
        flat
        dense
        icon="mdi-skip-next"
        :disable="!music.hasNext"
        :aria-label="t('playPage.nextSong')"
        @click="music.next()"
      />
      <q-btn flat dense icon="mdi-close" :aria-label="t('common.close')" @click="close()" />
    </div>
    <div
      v-if="!remoteDock && (editing || episode)"
      class="video-controls"
      :style="{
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
        :aria-label="skip[0]"
        :title="skip[0]"
        @click="skipToPosition(skip[1])"
      >
        <span>{{ skip[0] }}</span>
        <q-icon name="mdi-fast-forward-outline" />
      </q-btn>
      <q-btn
        flat
        dense
        v-if="!movie"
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
        v-if="!movie"
        :disable="busy || !navigation.hasNextEpisode.value"
        icon="mdi-skip-next"
        :aria-label="t('player.nextEpisode')"
        @click="changeEpisode('next')"
      />
      <q-btn
        v-if="desktop"
        flat
        dense
        class="sound"
        :icon="muted ? 'mdi-volume-off' : 'mdi-volume-high'"
        :aria-label="t(muted ? 'player.unmute' : 'player.mute')"
        :aria-pressed="muted"
        @click="toggleMute()"
      />
      <q-btn
        flat
        dense
        icon="mdi-tune"
        :aria-label="t('playPage.mediaOptions')"
        @click="openOptions"
      />
      <q-btn flat dense icon="mdi-close" :aria-label="t('common.close')" @click="close()" />
    </div>
  </Teleport>
  <div v-if="optionsOpen" class="mixer-layer" @pointerdown.self.prevent="optionsOpen = false">
    <div class="pip-options game-control-bar">
      <strong>{{ t('playPage.mediaOptions') }}</strong>
      <q-btn
        v-if="hasSplitMode"
        :disable="!compatibleGame"
        flat
        no-caps
        icon="mdi-view-split-vertical"
        :aria-pressed="split"
        :color="split ? 'primary' : undefined"
        :label="t('playPage.sideBySide')"
        @click="sideBySide = !sideBySide"
      />
      <small v-if="hasSplitMode && !compatibleGame">
        {{ t('playPage.splitResolution') }}
      </small>
      <q-btn
        v-if="!desktop && !locked && !split"
        flat
        no-caps
        icon="mdi-cursor-move"
        :label="t('playPage.movePip')"
        @click="beginMove"
      />
      <label v-if="!split" class="mix-row">
        <span>{{ t('playPage.pipTransparency') }}</span>
        <input
          v-model.number="transparency"
          type="range"
          min="0"
          max="90"
          step="5"
          :aria-label="t('playPage.pipTransparency')"
        />
        <output>{{ transparency }}%</output>
      </label>
      <q-toggle v-if="!browser" v-model="duck" :label="t('playPage.duckGame')" />
      <div v-for="group in trackGroups" :key="group.key">
        <strong>{{ t('playPage.nativePlayback.' + group.label) }}</strong>
        <div class="row">
          <q-btn
            v-for="option in group.options"
            :key="String(option.id)"
            dense
            flat
            no-caps
            :aria-pressed="group.selected === option.id"
            :icon="group.selected === option.id ? 'mdi-check' : undefined"
            :label="option.label"
            @click="chooseTrack(group.key, option.id)"
          />
        </div>
      </div>
      <span v-if="trackError">{{ t('playPage.gameVideoError') }}</span>
      <q-btn flat no-caps :label="t('common.close')" @click="optionsOpen = false" />
    </div>
  </div>
  <button v-if="moving" class="pip-message game-control-bar" @click="moving = false">
    {{ t('playPage.moveHelp') }}
  </button>
  <div v-if="countdown" class="pip-message game-control-bar" style="pointer-events: none">
    {{ t('player.nextEpisode') }} · {{ countdown }} s
  </div>
  <div v-if="mixer && !editing" class="mixer-layer" @pointerdown.self.prevent="mixer = false">
    <div class="audio-mixer game-control-bar" role="group" :aria-label="t('playPage.audioMixer')">
      <div v-if="systemVolume" class="mix-row">
        <q-btn
          flat
          round
          dense
          :disable="systemVolume.fixed"
          :icon="systemVolume.step ? 'mdi-volume-high' : 'mdi-volume-off'"
          :aria-label="t(systemVolume.step ? 'player.mute' : 'player.unmute')"
          @click="toggleSystemVolume()"
        />
        <label>
          {{ t('playPage.mediaVolume') }}
          <input
            type="range"
            min="0"
            :max="systemVolume.max"
            :disabled="systemVolume.fixed"
            :value="systemVolume.step"
            @input="setSystemVolume($event.target.valueAsNumber)"
          />
        </label>
        <output>{{ Math.round((100 * systemVolume.step) / systemVolume.max) }}%</output>
      </div>
      <div v-if="music" class="mix-row">
        <q-icon name="mdi-music-note" size="24px" class="q-mx-xs" />
        <label
          >{{ t('music') }}
          <input
            type="range"
            min="0"
            max="100"
            :value="Math.round(music.volume * 100)"
            @input="adjustMusic($event.target.valueAsNumber / 100)"
          />
        </label>
        <output>{{ Math.round(music.volume * 100) }}%</output>
      </div>
      <div v-for="channel in activeChannels" :key="channel" class="mix-row">
        <q-btn
          flat
          round
          dense
          :icon="
            levels[channel] === 0
              ? 'mdi-volume-off'
              : channel === 'pipGameVolume'
                ? 'mdi-gamepad-variant'
                : 'mdi-television-play'
          "
          :aria-label="
            t('playPage.' + (channel === 'pipVideoVolume' ? 'pipVideoVolume' : 'pipGameVolume')) +
            ' · ' +
            t(levels[channel] ? 'player.mute' : 'player.unmute')
          "
          :aria-pressed="levels[channel] === 0"
          @click="toggleChannel(channel)"
        />
        <label
          >{{
            t('playPage.' + (channel === 'pipVideoVolume' ? 'pipVideoVolume' : 'pipGameVolume'))
          }}
          <input
            type="range"
            min="0"
            max="100"
            step="1"
            :value="levels[channel]"
            @input="adjust(channel, $event.target.valueAsNumber)"
          />
        </label>
        <output>{{ levels[channel] }}%</output>
      </div>
      <q-btn
        flat
        round
        dense
        icon="mdi-check"
        :aria-label="t('common.close')"
        @click="mixer = false"
      />
    </div>
  </div>
</template>
<script setup>
import { playbackMimeType } from 'src/features/playback/playbackSource'
import { useGameVideoFrame } from './useGameVideoFrame'
import { useGameVideoTracks } from './useGameVideoTracks'
import { useGameMixer } from './useGameMixer'
import { useGameMediaInfo } from './useGameMediaInfo'
import { generateDeviceId } from 'src/shared/session/deviceIdentity'
import { otherOnlineDevices } from 'src/shared/devices/onlineDevices'
import { selectAndroidRemote as lockControls } from 'src/features/remote-control/androidRemoteMedia'
import { useGameRemote } from 'src/features/gaming/sessions/useGameRemote'
import GameMediaPicker from 'src/features/gaming/overlays/GameMediaPicker.vue'
import PlayStatusScreen from 'src/features/playback/PlayStatusScreen.vue'
import { usePlaybackPreparation } from 'src/features/playback/usePlaybackPreparation'
import { formatTime } from 'src/shared/composables/useMediaFormatters'
import { getMediaItem, getMediaSummary } from 'src/features/library/mediaApi'
import { useAudioPlayerStore } from 'src/features/music/audioPlayer'
import { playerTrack } from 'src/features/music/musicTracks'
import { ref, shallowRef, computed, watch, onBeforeUnmount } from 'vue'
import { getMyDevices } from 'src/shared/devices/deviceApi'
import { videoSample } from 'src/features/playback/progress/playbackSample'
import {
  getPlaybackResume,
  getContinueWatching,
  getShowResume,
  saveViewingHistory,
} from 'src/features/playback/progress/historyApi'
import {
  startPlayback,
  releaseStreamSession,
  getDirectFileUrl,
  getPlaylistUrl,
} from 'src/features/playback/usePlay'
import { useBrowserGameVideo } from 'src/features/gaming/overlays/useBrowserGameVideo'
import { useNativePlayback } from 'src/features/playback/native/useNativePlayback'
import {
  transcodeResolution,
  DEFAULT_TRANSCODE_OPTIONS,
} from 'src/features/playback/controls/usePlayerControls'

import { useEpisodeNavigation } from 'src/features/playback/useEpisodeNavigation'
import { gamePosition } from 'src/features/gaming/controllers/useGameLayout'
import { usePlaybackRetry, transportFailure } from 'src/features/playback/usePlaybackRetry'
import { useSkipMarkers } from 'src/features/playback/markers/useSkipMarkers'
import { useAuthStore } from 'src/shared/session/auth'
import { useI18n } from 'vue-i18n'

import { readPreferences } from 'src/features/gaming/sessions/gamePreferences'

const emit = defineEmits([
  'preview-frame',
  'split',
  'video-opacity',
  'companion',
  'frame',
  'game-volume',
  'toggle-toolbar',
  'show-toolbar',
])
const props = defineProps({
  desktop: Boolean,
  embedded: Boolean,
  gameResolution: String,
  launchResolution: String,
  browser: Boolean,
  frame: Object,
  editing: Boolean,
  dock: Object,
  avoidToolbar: Boolean,
  locked: Boolean,
  opacity: { type: Number, default: 1 },
  scale: { type: Number, default: 1 },
})
const music = shallowRef(null)
const movie = ref(false)
const stored = readPreferences()
const episode = ref(null)
const { t } = useI18n()
const auth = useAuthStore()
const {
  remote,
  volume: receiverVolume,
  select,
  action: remoteAction,
  send,
  supported,
  failed: commandFailed,
  toggle: remoteToggle,
  online,
} = useGameRemote(() => props.avoidToolbar && !props.editing, updateSuggestion)
const suggestions = ref([])
let devices = []
let refreshed = 0
function updateSuggestion(data) {
  const match = devices.find((d) => d.device_id === data.device_id)
  if (!match) return
  match.is_playing = data.is_playing
  match.current_media_title = data.media_title
  suggestions.value = devices.filter((d) => d.is_playing && d.current_media_title)
}
watch(
  () => props.avoidToolbar,
  async (visible) => {
    if (!visible || !auth.deviceId || remote.targetDevice || Date.now() - refreshed < 10000) return
    refreshed = Date.now()
    try {
      const data = await getMyDevices()
      devices = otherOnlineDevices(data, auth.deviceId)
      suggestions.value = devices.filter((d) => d.is_playing && d.current_media_title)
    } catch {
      suggestions.value = []
    }
  },
  { immediate: true },
)
const remoteDock = computed(() => !props.editing && remote.targetDevice)
const remoteMedia = computed(() => remote.targetNowPlaying)
watch([remoteMedia, online, () => auth.user?.guid], ([media, active, owner]) => {
  if (!active || !owner || !media?.media_guid) return lockControls({})
  lockControls({
    owner,
    device: remote.targetDevice.device_id,
    guid: media.media_guid,
    kind: media.media_type,
    name: remote.targetDevice.name || remote.targetDevice.browser || 'Streamarr',
    title: media.media_title || 'Streamarr',
    playing: media.is_playing,
    position: media.position_seconds,
    duration: media.duration_seconds,
    commands: remote.supportedCommands,
  })
})
onBeforeUnmount(() => lockControls({}))
const remoteVolume = ref(false)
const remoteKeys = [
  ['previous', 'previous', 'mdi-skip-previous', 'previous'],
  ['rewind', 'skip_backward', 'mdi-rewind-10', 'skipBackward'],
  ['pause', '', '', ''],
  ['forward', 'skip_forward', 'mdi-fast-forward-10', 'skipForward'],
  ['next', 'next', 'mdi-skip-next', 'next'],
  ['stop', 'stop', 'mdi-stop', 'stopCommand'],
]
function selectDevice(device) {
  remoteVolume.value = false
  select(device)
  if (visible.value) dismiss()
  emit('show-toolbar')
}
async function playSelection(item, queue) {
  if (!remote.targetDevice) return chooseMedia(item, queue)
  if (busy.value) return
  const guid = item.song_guid || item.episode_guid || item.movie_guid
  busy.value = true
  const id = ++generation
  const ok = await send('play_command', { guid, position: item.progress_seconds || 0 })
  if (generation !== id) return
  busy.value = false
  dismiss()
  emit('show-toolbar')
  return ok
}
const visible = ref(false)
const busy = ref(false)
const failed = ref(false)
const items = ref([])
let generation = 0
let current = null
let startingDesktop = false
const pendingVideo = shallowRef(null)
const {
  screen: preparation,
  acceptQuality,
  confirmedQuality,
  handlePlayAction,
  reset: resetPreparation,
} = usePlaybackPreparation({
  uuid: computed(() => pendingVideo.value?.guid),
  onAvailable: resumeVideo,
  onRequest: close,
})

function resumeVideo() {
  const pending = pendingVideo.value
  if (!pending) return
  pendingVideo.value = null
  busy.value = false
  return play(pending.item, pending.paused, { continuing: true })
}

const recovery = usePlaybackRetry(episode)
const playbackItem = () => current
const { track, nowPlaying, cover, seriesGuid } = useGameMediaInfo({
  episode,
  music,
  playback: playbackItem,
})
const navigation = useEpisodeNavigation({ uuid: episode, contentType: ref('episode') })
const webHost = ref(null)
const player = props.browser
  ? useBrowserGameVideo(webHost, { onSeek: restart, onProgress: report })
  : useNativePlayback({
      gameOverlay: true,
      releaseSession: props.desktop ? releaseStreamSession : undefined,
      onProgress: report,
      onSeek: restart,
    })

const paused = computed(() => player.state.value.paused)
const waiting = computed(() => !player.state.value.loaded || busy.value)

const {
  optionsOpen,
  trackError,
  trackGroups,
  openOptions,
  chooseTrack,
  resetTracks,
  trackContext,
} = useGameVideoTracks({
  player,
  episode,
  waiting,
  browser: props.browser,
  playback: playbackItem,
  onChange: () => emit('companion'),
})
const {
  duck,
  muted,
  mixer,
  levels,
  activeChannels,
  adjust,
  toggleChannel,
  persistVolume,
  volumeIcon,
  systemVolume,
  setSystemVolume,
  toggleSystemVolume,
  restoreGameVolume,
  adjustMusic,
  applyMusicVolume,
  restoreMusicVolume,
  restoreMix,
} = useGameMixer(props, emit, { stored, episode, player, music, trackError })
const {
  split,
  hasSplitMode,
  sideBySide,
  compatibleGame,
  videoOpacity,
  transparency,
  frameSize,
  framePoint,
  moving,
  beginMove,
  moveFrame,
  volumeGesture,
  target,
  grab,
  move,
  release,
  resetFrame,
  toggleSize,
} = useGameVideoFrame(props, emit, {
  stored,
  episode,
  music,
  optionsOpen,
  waiting,
  levels,
  adjust,
  persistVolume,
  togglePause: () => player.setPaused(!paused.value),
})
async function toggleMute() {
  const next = !muted.value
  const id = generation
  try {
    await player.setTrackProperty('mute', next)
    if (id === generation) muted.value = next
  } catch {
    // The native surface may have closed while dispatching the control.
  }
}

function changeEpisode(action, completed = false) {
  if (movie.value || !current || busy.value || !['next', 'previous'].includes(action)) return
  const target =
    action === 'next' ? navigation.nextEpisodeData.value : navigation.previousEpisodeData.value
  if (!target?.guid) return
  report(completed ? duration.value : player.state.value.position, duration.value)
  return play({
    episode_guid: target.guid,
    show_title: current.item.show_title,
    show_guid: seriesGuid.value,
    media_item: target,
    duration_seconds: target.duration,
    progress_seconds: 0,
  })
}

function updateNavigation(guid) {
  episode.value = guid
  emit('show-toolbar')
  navigation.resetEpisodeNavigation()
  if (!movie.value) void navigation.checkEpisodeNavigation()
}
const position = computed(
  () => (music.value ? music.value.currentTime : player.state.value.position) || 0,
)
const total = computed(() => (music.value ? music.value.duration : duration.value))
function seekTo(seconds) {
  if (music.value) music.value.seek(seconds)
  else if (!waiting.value) player.seek(seconds)
}
const countdown = computed(() => {
  if (movie.value || !episode.value || !navigation.nextEpisodeData.value?.guid || waiting.value)
    return 0
  const left = Math.ceil(total.value - position.value)
  return left > 0 && left <= 10 ? left : 0
})
const markers = ref(null)
const prefs = ref({})
const duration = computed(() => player.state.value.duration || 0)
const { skipAction, skipToPosition } = useSkipMarkers({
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
  return skipAction(t) ?? null
})

async function finish() {
  if (busy.value || !current) return
  if (!movie.value) {
    // A resumed episode can end before the next-episode request completes.
    const id = generation
    if (!(await navigation.navigationReady())) return
    if (generation !== id || busy.value || !current) return
    if (navigation.nextEpisodeData.value?.guid) return changeEpisode('next', true)
  }
  close(duration.value)
}

function restart(seconds, paused) {
  if (!current || busy.value) return
  return play({ ...current.item, progress_seconds: seconds }, paused)
}

function report(position, duration, event) {
  if (!current || !player.state.value.loaded || !position || !duration) return
  saveViewingHistory({
    content_type: current.item.movie_guid ? 'movie' : 'episode',
    content_guid: current.guid,
    playback_id: current.playbackId,
    event_name: event || (player.state.value.paused ? 'pause' : 'progress'),
    telemetry: videoSample(current.stream?.stream_info, current.stream?.playback_method),
    progress_seconds: Math.floor(position),
    duration_seconds: Math.floor(duration),
    progress_percentage: Math.min(100, (position * 100) / duration),
  }).catch(() => {})
}

function endSession(stream) {
  if (stream?.session_id) return releaseStreamSession(stream.session_id, stream.token)
}

function close(endPosition) {
  pendingVideo.value = null
  resetPreparation()
  recovery.cancel()
  resetFrame()
  resetTracks()
  generation++
  visible.value = busy.value = false
  const pending = startingDesktop
  startingDesktop = false
  if (music.value) {
    music.value.close()
    restoreMusicVolume()
    music.value = null
    restoreGameVolume()
  }
  if (!current) {
    if (pending) player.stop()
    return
  }
  const { position, duration } = player.state.value
  report(typeof endPosition === 'number' ? endPosition : position, duration, 'stop')
  const { stream } = current
  current = null
  episode.value = null
  movie.value = false
  muted.value = false
  mixer.value = false
  restoreGameVolume()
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
    emit('toggle-toolbar')
    return
  }
  return openPicker()
}

function dismiss() {
  if (pendingVideo.value) return close()
  if (busy.value && current) return
  generation++
  visible.value = busy.value = false
}

// Legacy history also puts shows, games and songs in movie_guid.
// Only a playable episode can supply the seek position for a series.
async function resumeItem(item) {
  if (item.episode_guid || item.song_guid) return { ...item, movie_guid: null }
  const type = (item.media_item?.media_type || item.content_type || '').toUpperCase()
  const guid = item.media_item?.guid || item.movie_guid
  if (!guid) return null
  if (type === 'EPISODES') return { ...item, episode_guid: guid, movie_guid: null }
  if (type === 'SONGS') return { ...item, song_guid: guid, movie_guid: null }
  if (type === 'SHOWS' || type === 'SHOW') {
    const resume = await getShowResume(guid).catch(() => null)
    if (!resume?.episode?.guid) return null
    return {
      episode_guid: resume.episode.guid,
      media_item: resume.episode,
      show_title: item.media_item?.title,
      show_guid: guid,
      season_number: resume.season_number,
      episode_number: resume.episode_number,
      progress_seconds: resume.progress_seconds ?? 0,
    }
  }
  return ['', 'MOVIE', 'MOVIES'].includes(type) ? { ...item, movie_guid: guid } : null
}

async function openPicker() {
  if (visible.value) return dismiss()
  if (busy.value) return
  const id = ++generation
  visible.value = busy.value = true
  failed.value = false
  try {
    const data = await getContinueWatching({ limit: 50 })
    if (generation !== id) return
    const playable = await Promise.all(data.map(resumeItem))
    if (generation === id) items.value = playable.filter(Boolean)
  } catch {
    if (generation === id) failed.value = true
  } finally {
    if (generation === id) busy.value = false
  }
}

async function chooseMedia(item, queue) {
  if (busy.value) return
  if (music.value || item.song_guid) close()
  if (item.song_guid) {
    const audio = useAudioPlayerStore()
    music.value = audio
    applyMusicVolume(item.music_volume)
    emit('show-toolbar')
    emit('game-volume', levels.value.pipGameVolume / 100)
    const track = playerTrack({ ...item.media_item, guid: item.song_guid })
    const playlist = queue?.filter((song) => song?.guid).map((song) => playerTrack(song))
    await audio.play(track, playlist)
    return
  }
  if (current) report(player.state.value.position, duration.value)
  return play(item)
}

async function play(item, paused = false, { recovering = false, continuing = false } = {}) {
  if (busy.value) return
  if (!recovering) recovery.cancel()
  busy.value = true
  const id = ++generation
  const guid = item.episode_guid || item.movie_guid
  const playbackId = current?.guid === guid ? current.playbackId : crypto.randomUUID()
  if (!continuing && current?.guid !== guid) resetPreparation()
  const wait = (response) => {
    pendingVideo.value = { guid, item, paused }
    visible.value = true
    return handlePlayAction(response)
  }
  resetTracks()
  movie.value = Boolean(item.movie_guid)
  try {
    if (!continuing && current) {
      const previous = current
      if (guid !== previous.guid && !player.state.value.ended) await player.setPaused(true)
      if (id !== generation) return
      await endSession(previous.stream)
      if (id !== generation) return
      markers.value = null
    } else if (!continuing) {
      await player.subscribe?.()
      if (id !== generation) return
      const preferences = await auth.fetchPlaybackPreferences().catch(() => ({}))
      if (id !== generation) return
      prefs.value = preferences
    }
    if (props.desktop) {
      // The desktop shell negotiates playback, using the active profile and DNS pin.
      // Stop first so the previous monitor cannot end the new episode.
      if (current && !continuing) await player.stop()
      if (id !== generation) return
      startingDesktop = true
      const position = item.progress_seconds ?? 0
      const summary = confirmedQuality.value
        ? await player.start(guid, position, { confirmedQuality: confirmedQuality.value })
        : await player.start(guid, position)
      if (id !== generation) return
      if (summary?.play_action) return wait(summary.play_action)
      current = {
        guid,
        item,
        playbackId,
        stream: { stream_info: summary?.stream_info, playback_method: summary?.playback_method },
      }
      if (player.state.value.active === false) return fail()
      emit('game-volume', levels.value.pipGameVolume / 100)
      await player.setTrackProperty('volume', levels.value.pipVideoVolume)
      if (id !== generation) return
      if (paused) await player.setPaused(true)
      if (id !== generation) return
      await player.setTrackProperty('mute', muted.value)
      if (id !== generation) return
      visible.value = busy.value = false
      markers.value = summary?.markers ?? null
      void updateNavigation(guid)
      return
    }
    const videoHeight = props.browser && sideBySide.value && compatibleGame.value ? 1080 : 480
    const stream = await startPlayback(guid, {
      ...(confirmedQuality.value && { confirmed_quality: confirmedQuality.value }),
      start_position: item.progress_seconds,
      ...DEFAULT_TRANSCODE_OPTIONS,
      resolution: transcodeResolution(videoHeight),
      client_max_resolution: videoHeight + 'p',
      supported_video_codecs: ['h264'],
      supported_audio_codecs: ['aac'],
    })
    if (id !== generation) return endSession(stream)
    if (!stream.token && stream.status) return wait(stream)
    if (!stream.token || (!stream.direct_play && !stream.session_id)) {
      endSession(stream)
      return fail()
    }
    current = { guid, stream, item, playbackId }
    emit('game-volume', levels.value.pipGameVolume / 100)
    await player.open({
      ...(props.browser
        ? { token: stream.token, sessionId: stream.session_id, mimeType: playbackMimeType(stream) }
        : {}),
      gameOverlay: true,
      videoVolume: levels.value.pipVideoVolume / 100,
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
  } catch (error) {
    if (generation !== id) return
    if (recovering && transportFailure(error) && retryVideo(item, paused)) return
    fail()
  } finally {
    if (id === generation) startingDesktop = false
  }
}

function retryVideo(item, paused) {
  const id = generation
  busy.value = false
  return recovery.schedule(() => {
    if (id === generation && current) void play(item, paused, { recovering: true })
  })
}

watch(player.state, (state) => {
  if (!current || busy.value || recovery.waiting.value) return
  if (state.error || (props.desktop && state.active === false)) {
    const item = {
      ...current.item,
      progress_seconds: state.position ?? current.item.progress_seconds,
    }
    if (transportFailure(state) && retryVideo(item, state.paused)) return
    fail()
  } else if (state.ended) finish()
})
onBeforeUnmount(close)
// Shared by the game window shortcuts and the normal controller controls.
function action(name) {
  if (name === 'picker') return openPicker()
  if (remoteDock.value) return remoteAction(name)
  if (music.value && ['pause', 'previous', 'next'].includes(name)) {
    return name === 'pause' ? music.value.togglePlay() : music.value[name]()
  }
  if (name === 'close') return close()
  if (!current || waiting.value) return
  switch (name) {
    case 'pause':
      return player.setPaused(!paused.value)
    case 'rewind':
      return player.seek(-10, true)
    case 'forward':
      return player.seek(10, true)
    case 'previous':
    case 'next':
      return changeEpisode(name)
    case 'mute':
      return toggleMute()
    case 'size':
      if (!props.locked) return toggleSize()
      break
    case 'skip':
      if (skip.value) return skipToPosition(skip.value[1])
  }
}
let playback
function snapshot() {
  const guid = track.value?.guid || episode.value
  if (busy.value) return undefined
  if (!guid) return null
  if (playback?.generation !== generation || playback?.guid !== guid) {
    playback = { generation, guid, id: generateDeviceId() }
  }
  const length = music.value ? music.value.duration : duration.value
  return {
    guid,
    playback_id: playback.id,
    encoder_session: current?.stream?.session_id ?? player.summary?.value?.session_id,
    duration: Number.isFinite(length) && length > 0 && length <= 604800 ? length : undefined,
    kind: music.value ? 'song' : movie.value ? 'movie' : 'episode',
    game_volume: levels.value.pipGameVolume,
    ...(music.value
      ? { music_volume: Math.round(music.value.volume * 100) }
      : {
          video_volume: muted.value ? 0 : levels.value.pipVideoVolume,
          ...trackContext(),
        }),
    paused: music.value ? !music.value.isPlaying : !!paused.value,
    position:
      music.value || player.state.value.loaded
        ? position.value
        : current?.item.progress_seconds || 0,
    show: current?.item.show_title,
    season: current?.item.season_number ?? current?.item.media_item?.season_number,
    episode: current?.item.episode_number ?? current?.item.media_item?.sequence_number,
  }
}
async function restore(media) {
  const id = generation
  const item = await getMediaItem(media.guid).catch(() => null)
  if (!item || generation !== id || current || music.value || busy.value) return
  restoreMix(media)
  if (media.kind === 'song') {
    await chooseMedia(
      { song_guid: media.guid, media_item: item, music_volume: media.music_volume },
      [item],
    )
    if (track.value?.guid !== media.guid) return
    music.value.seek(media.position)
    if (media.paused && music.value.isPlaying) music.value.togglePlay()
  } else {
    await play(
      {
        [media.kind === 'movie' ? 'movie_guid' : 'episode_guid']: media.guid,
        media_item: item,
        show_title: media.show,
        season_number: media.season,
        episode_number: media.episode,
        progress_seconds: Math.round(media.position),
        handoff: media,
      },
      media.paused,
    )
  }
}
// Also publish seeks, including controller shortcuts and intro skips.
watch(position, (next, previous) => {
  if (!busy.value && (next < previous - 1 || next > previous + 3)) emit('companion')
})
watch([episode, track, paused, () => music.value?.isPlaying], () => emit('companion'), {
  flush: 'post',
})
const picker = ref(null)
function navigate(action) {
  if (pendingVideo.value) {
    if (action === 'back') return dismiss()
    if (action !== 'activate') return
    if (preparation.value.status === 'confirm_quality') return acceptQuality()
    if (['error', 'no-release'].includes(preparation.value.status)) return resumeVideo()
    return
  }
  picker.value?.navigate(action)
}
// Keep game companion commands on this player. Never relay to another selected device.
async function remoteCommand({ action: command, item_guid: guid, position, level }) {
  if (props.editing || remoteDock.value) return
  if (command === 'stop') return close()
  if (busy.value) return
  if (command === 'play') {
    if (!guid || music.value || current) return
    const id = ++generation
    const cancelled = () =>
      id !== generation || current || music.value || remoteDock.value || props.editing
    try {
      const prior = await getPlaybackResume(guid)
      if (cancelled()) return
      const media = prior?.media_item ?? (await getMediaSummary(guid))
      if (cancelled() || !media || !['EPISODES', 'MOVIES', 'SONGS'].includes(media.media_type))
        return
      const entry = await resumeItem({ ...prior, media_item: media })
      if (entry && !cancelled()) await chooseMedia(entry)
    } catch {
      if (!cancelled()) fail()
    }
    return
  }
  if (!music.value && !current) return
  if (command === 'next' || command === 'previous') return action(command)
  if (command === 'seek' && Number.isFinite(position)) return seekTo(position)
  if (command === 'volume' && level >= 0 && level <= 1) {
    if (music.value) return adjustMusic(level)
    return adjust('pipVideoVolume', Math.round(level * 100))
  }
  if (command === 'pause' || command === 'resume') {
    const isPaused = music.value ? !music.value.isPlaying : paused.value
    if (isPaused !== (command === 'pause')) return action('pause')
  }
}
defineExpose({
  remoteCommand,
  nowPlaying,
  optionsOpen,
  moving,
  moveFrame,
  snapshot,
  restore,
  countdown,
  navigate,
  toggle,
  openPicker,
  dismiss,
  close,
  visible,
  action,
  mixer,
  volumeIcon,
})
</script>
<style scoped>
.video-preparation {
  position: absolute;
  inset: 0;
  display: grid;
  place-items: center;
  z-index: 28;
  background: #02071055;
}
.video-preparation .mini-video {
  width: min(460px, 94%);
  max-height: 92%;
  border-radius: 18px;
  overflow: auto;
  position: relative;
  color: white;
}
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
.swipe-level {
  position: absolute;
  inset: 0;
  margin: auto;
  width: fit-content;
  height: fit-content;
  background: var(--game-panel);
  border-radius: 20px;
  color: white;
  padding: 6px 12px;
  z-index: 1;
}
.browser-pip {
  position: absolute;
  inset: 0;
  pointer-events: none;
  background: black;
  border-radius: 8px;
  overflow: hidden;
}
.pip-target.desktop {
  top: 5%;
  right: 1.5%;
  width: min(calc(25cqw * var(--pip-size)), 90cqw, 140cqh);
  border: 1px dashed #ffffff70;
  border-radius: 12px;
  cursor: grab;
}
.pip-target.embedded:not(.preview) {
  border-color: transparent;
  background: transparent;
}
.pip-target.split {
  inset: 0 0 0 auto;
  width: 50%;
  height: 100%;
  aspect-ratio: auto;
  border: none;
  cursor: default;
  .browser-pip {
    border-radius: 0;
  }
}
.pip-target.preview {
  display: grid;
  place-items: center;
  color: white;
  background: var(--game-glass);
}
.remote-suggestions {
  display: flex;
  max-width: 100%;
  overflow-x: auto;
  padding: 3px 8px;
}
.remote-suggestions span {
  max-width: 52vw;
}
.video-controls {
  flex: none;
  justify-content: center;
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
  background: #1468bf;
  border-radius: 20px;
  padding-inline: 10px;
}
.video-skip .q-icon {
  display: none;
}
.mixer-layer {
  position: absolute;
  inset: 0;
  display: grid;
  place-items: center;
  z-index: 26;
}
.audio-mixer {
  display: grid;
  grid-template-columns: 1fr auto;
  grid-template-rows: repeat(3, auto);
  align-items: center;
  gap: 4px 12px;
  padding: 10px 14px;
  width: min(390px, 94%);
  background: var(--game-panel);
  font-size: 14px;
}
.audio-mixer > .q-btn {
  grid-column: 2;
  grid-row: 1/-1;
  background: var(--game-active);
}
.mix-row,
.mix-row label {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}
.mix-row label,
.mix-row input {
  flex: 1;
  min-width: 0;
}
.mix-row input {
  height: 40px;
  accent-color: #6db9ff;
  touch-action: none;
}
.mix-row output {
  width: 4ch;
  text-align: right;
  font-variant-numeric: tabular-nums;
}
.mix-row [aria-pressed='true'] {
  color: #ffaba8;
}
.pip-message {
  position: absolute;
  bottom: 14%;
  left: 50%;
  transform: translateX(-50%);
  z-index: 24;
  padding: 8px 14px;
}
.pip-options {
  display: grid;
  gap: 6px;
  max-height: 85%;
  overflow: auto;
  max-width: 90%;
  padding: 14px;
  background: var(--game-panel);
}
.pip-progress {
  display: flex;
  flex: 1 1 auto;
  min-width: min-content;
  align-items: center;
  gap: 6px;
  padding: 0 10px;
  font-size: 11px;
  font-variant-numeric: tabular-nums;
}
.pip-progress input {
  flex: 1;
  min-width: 56px;
  width: clamp(85px, 11vw, 140px);
  height: 34px;
  margin: 0;
  accent-color: #88d1ff;
}
.album-art {
  width: 34px;
  height: 34px;
  border-radius: 6px;
  object-fit: cover;
  position: absolute;
  left: 8px;
  top: 50%;
  transform: translateY(-50%);
}
.album-art.portrait {
  width: 25px;
  height: 36px;
  border-radius: 4px;
}
.now-playing:has(.album-art:not([hidden])) {
  padding-left: 50px;
  min-height: 40px;
}
.now-playing:has(.portrait:not([hidden])) {
  padding-left: 41px;
}
.now-playing {
  flex: 0 1 auto;
  min-width: 110px;
  max-width: clamp(145px, 19vw, 210px);
  align-content: center;
  position: relative;
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  justify-items: start;
  font-size: 13px;
  line-height: 1.35;
  padding: 0 4px;
}
@container (max-width: 1050px) {
  .video-skip span {
    display: none;
  }
  .video-skip .q-icon {
    display: inline-flex;
  }
}
@container (max-width: 850px) {
  .pip-progress span:last-child {
    display: none;
  }
  .pip-progress {
    padding: 0 6px;
  }
}
@container (max-width: 760px) {
  .pip-progress span {
    display: none;
  }
  .video-controls .q-btn {
    min-width: 34px;
  }
}
.now-playing > * {
  max-width: 100%;
}
.now-playing span {
  color: #c4d9ef;
  font-size: 12px;
}
</style>
