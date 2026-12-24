<template>
  <q-page
    class="play-page"
    :class="{ 'mini-video': mini }"
    :data-tv-game="status === 'game-streaming' ? '' : undefined"
  >
    <q-btn
      v-if="mini && status !== 'streamable'"
      class="absolute-top-right z-top"
      flat
      round
      icon="mdi-close"
      :aria-label="t('common.close')"
      @click="emit('dismiss')"
    />
    <!-- Status screens: loading, downloading, error, no-release -->
    <PlayStatusScreen
      v-if="loading || status === 'downloading' || status === 'error' || status === 'no-release'"
      :loading="loading"
      :status="status"
      :content-info="contentInfo"
      :content-type="contentType"
      :download-progress="downloadProgress"
      :download-phase="downloadPhase"
      :error-message="errorMessage"
      @back="goBack"
      @retry="checkContent"
      @search-releases="searchReleases"
    />

    <!-- Book Reader -->
    <BookReader
      v-else-if="status === 'book-reading'"
      :key="bookFileUrl"
      :file-url="bookFileUrl"
      @back="goBack"
      :format="bookFormat"
      :file-name="bookFileName"
      :media-guid="uuid"
    />

    <div
      v-else-if="status === 'game-platform-select'"
      class="game-platform-select column flex-center q-pa-lg"
    >
      <div class="game-launch-panel">
        <h1 class="text-h5 q-my-none">{{ contentInfo?.title || t('common.playGame') }}</h1>
        <q-select
          v-model="selectedResolution"
          outlined
          dark
          emit-value
          map-options
          :label="t('playPage.gameResolution')"
          :options="launchResolutions"
        />
        <div v-if="gamePlatforms.length > 1" class="text-subtitle2">
          {{ t('playPage.choosePlatform') }}
        </div>
        <q-btn
          v-for="p in gamePlatforms.length ? gamePlatforms : [{ platform: null, downloaded: true }]"
          :key="p.platform || 'default'"
          color="primary"
          icon="mdi-play"
          no-caps
          :label="
            (gamePlatforms.length > 1 || p.experimental ? p.label + ' · ' : '') +
            (p.experimental ? t('adminRuntimes.experimental') + ' · ' : '') +
            t(p.downloaded === false ? 'playPage.downloadAndPlay' : 'playPage.play')
          "
          @click="onSelectPlatform(p.platform)"
        />
        <q-btn flat no-caps icon="mdi-arrow-left" :label="t('common.back')" @click="goBack" />
      </div>
    </div>

    <!-- The native player shares the game controls and overlays. -->
    <GameStreamView
      @summary="gameSummary"
      v-else-if="status === 'native-game-streaming' && nativeGame?.running"
      :desktop-state="nativeGame"
      :remote-launch="!!remoteGame"
      :attached="Boolean(route.query.session)"
      :party-controller="partyController"
      :party-guest="partyGuest"
      :local-pads="localPads || 1"
      @party-reconnected="partyStore.fetchPartyDetails()"
      :party-session="partyStore.activeParty?.game_session_id"
      :takeover="route.query.mode === 'takeover'"
      :session-id="nativeGame.sessionId || ''"
      :key="'desktop-' + uuid"
      :game-media="contentInfo"
      :game-id="uuid"
      :game-title="contentTitle"
      :launch-resolution="selectedResolution"
      @match-resolution="matchResolution"
      @fullscreen="toggleGameFullscreen"
      @disconnected="disconnectNativeGame"
    />
    <!-- Game Streaming via Coordinator (web path) -->
    <GameStreamView
      @summary="gameSummary"
      v-else-if="status === 'game-streaming'"
      :remote-launch="!!remoteGame"
      :session-id="gameSessionId"
      :game-size="gameSize"
      :attached="Boolean(route.query.session)"
      :party-controller="partyController"
      :party-guest="partyGuest"
      :local-pads="localPads || 1"
      @party-reconnected="partyStore.fetchPartyDetails()"
      :party-session="partyStore.activeParty?.game_session_id"
      :takeover="route.query.mode === 'takeover'"
      :ws-ticket="wsTicket"
      :websocket-url="websocketUrl"
      :ice-servers="gameIceServers"
      :key="'game-' + uuid"
      :game-id="uuid"
      :game-media="contentInfo"
      :game-title="contentTitle"
      :launch-resolution="selectedResolution"
      @back="goBack"
      @retry="checkContent"
      @disconnected="leaveGame"
    />

    <!--
      Native playback: the video is rendered beneath this transparent overlay,
      inside this same desktop window.
    -->
    <native-playback-view
      ref="nativeView"
      @volume-status="nativeVolume = $event"
      v-else-if="status === 'native-streaming'"
      :title="contentTitle"
      :hint="nativePlaybackHint"
      :loaded="nativePlayer.state.value.loaded"
      :position="nativePlayer.state.value.position"
      :buffered-seconds="nativePlayer.state.value.bufferedSeconds"
      :duration="nativePlayer.state.value.duration || videoDuration || 0"
      @seek-to="nativePlayer.seek"
      :tracks="nativeTracks"
      :notices="nativePlayer.state.value.notices"
      :subtitle="contentSubtitle"
      :desktop="isDesktopApp()"
      :item-guid="uuid"
      :offline="localOnly()"
      :retry="desktopRetry"
      :trickplay="desktopSprites"
      :next-up="desktopNext"
      :markers="markers"
      :skip="nativeSkip"
      :qualities="qualityChoices"
      :quality="selectedQuality"
      :transcoding="nativePlayer.summary.value?.is_transcode"
      @change-quality="changeDesktopQuality"
      @cancel-next="cancelDesktopNext"
      @skip="seekNativeMarker"
      @property="nativePlayer.setTrackProperty"
      :rate="nativePlayer.state.value.rate || 1"
      :in-party="partyStore.isInParty"
      :show-navigation="showPlaybackNavigation"
      :has-previous="hasPreviousPlaybackItem"
      :has-next="hasNextPlaybackItem"
      @previous="playPreviousPlaybackItem"
      @next="playNextPlaybackItem"
      @party="openNativeParty"
      @speed="nativePlayer.setTrackProperty('speed', $event)"
      :is-paused="nativePlayer.state.value.paused"
      @close="goBack"
      @toggle-pause="onNativeTogglePause"
      @seek="onNativeSeek"
      @toggle-fullscreen="nativePlayer.toggleFullscreen"
      @restart="restartNativePlayback"
      @select-audio="onSelectAudioTrack"
      @select-subtitle="onSelectSubtitleTrack"
    />

    <!-- Video Player with Custom Controls (when streamable) -->
    <div ref="playerWrapperRef" v-else-if="status === 'streamable'" class="player-wrapper">
      <video-player
        :key="webSourceVersion"
        class="video-container"
        :sources="videoSources"
        :controls="false"
        :liveui="false"
        autoplay="play"
        :loop="false"
        :volume="0.6"
        @mounted="onPlayerMounted"
        @ready="onPlayerReady"
        @timeupdate="onTimeUpdate"
        @volumechange="onTimeUpdate"
        @ended="handleBrowserEnd"
      />

      <!-- Custom Player Controls Overlay -->
      <div v-if="mini" class="mini-controls">
        <q-btn
          flat
          round
          icon="mdi-arrow-expand"
          :aria-label="t('settings.expandVideo')"
          @click="emit('expand')"
        />
        <q-btn
          flat
          round
          :icon="isPlaying ? 'mdi-pause' : 'mdi-play'"
          :aria-label="t(isPlaying ? 'common.pause' : 'common.play')"
          @click="togglePlayPause"
        />
        <q-btn
          flat
          round
          icon="mdi-close"
          :aria-label="t('common.close')"
          @click="emit('dismiss')"
        />
      </div>
      <CustomPlayerControls
        ref="webControls"
        v-show="!mini"
        :item-guid="uuid"
        :markers="markers"
        :player-state="playerControlState"
        :media-state="mediaControlState"
        :navigation-state="navigationControlState"
        :stream-state="streamControlState"
        :trickplay="trickplayManifest"
        @seek="handleSeek"
        @change-audio-track="handleAudioTrackChange"
        @toggle-play="togglePlayPause"
        @toggle-mute="toggleMute"
        @volume-change="setVolume"
        @toggle-fullscreen="toggleFullscreen"
        @back="goBack"
        @next-episode="playNextPlaybackItem"
        @previous-episode="playPreviousPlaybackItem"
        @toggle-favorite="toggleFavorite"
        @select-quality="handleQualityChange"
        @identify-song="handleIdentifySong"
        @report-problem="showReportDialog = true"
      >
        <template #window-control>
          <q-btn
            v-if="!partyStore.isInParty && !localOnly()"
            flat
            round
            dense
            icon="mdi-devices"
            :aria-label="t('playPage.nativePlayback.transfer')"
          >
            <q-menu
              ><div class="q-pa-md column">
                <DesktopHandoff
                  :guid="uuid"
                  :position="wsStore.currentPlayback.value.position"
                  @sent="goBack"
                /></div
            ></q-menu>
          </q-btn>
          <q-btn
            v-if="!isAndroidApp() && !isDesktopApp() && !partyStore.isInParty"
            class="minimize-video"
            flat
            round
            dense
            icon="mdi-picture-in-picture-bottom-right"
            :aria-label="t('settings.miniVideo')"
            @click="emit('minimize')"
          />
        </template>
      </CustomPlayerControls>

      <!-- Report Problem Dialog -->
      <ReportProblemDialog v-model="showReportDialog" :media-uuid="uuid" @submitted="goBack" />

      <!-- Skip Intro/Outro Overlays -->
      <SkipOverlay
        :visible="!mini && showSkipIntro"
        :label="$t('player.skipIntro')"
        @skip="skipToPosition(activeIntroMarker?.end)"
      />
      <SkipOverlay
        :visible="!mini && creditsTarget != null"
        :label="$t('player.skipCredits')"
        @skip="skipToPosition(creditsTarget)"
      />

      <!-- Song Identification Result -->
      <IdentifySongDialog v-model="showSongDialog" :song="identifiedSong" :error="songError" />
    </div>
  </q-page>
</template>

<script setup>
import {
  computed,
  defineAsyncComponent,
  ref,
  onMounted,
  onBeforeUnmount,
  onUnmounted,
  watch,
} from 'vue'
import { storeToRefs } from 'pinia'
import { useRoute, useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { useAuthStore } from 'src/shared/session/auth'
import { useVideoPlayerStore } from 'src/features/playback/videoPlayer'
import { usePlaybackMarkers } from 'src/features/playback/markers/usePlaybackMarkers'
import { playbackMimeType } from 'src/features/playback/playbackSource'
import { useWebSocket } from 'src/shared/api/useWebSocket'
import { useFavorite } from 'src/features/library/useFavorite'
import { useOfflineStore } from 'src/features/downloads/offline'
import { useRemoteControlStore } from 'src/features/remote-control/remoteControl'
import { Dialog, Notify } from 'quasar'
import { formatFileSize } from 'src/shared/composables/useMediaFormatters'
import PartyDialog from 'src/features/parties/PartyDialog.vue'
import { usePartyStore } from 'src/features/parties/party'
import { usePartyConnection } from 'src/features/parties/usePartyWebSocket'
import {
  startPlayback as startUnifiedPlayback,
  getDirectFileUrl,
  getPlaylistUrl,
  stopStreaming,
} from 'src/features/playback/usePlay'
import { logger } from 'src/shared/utils/logger'
import { realPlayerTime } from 'src/features/playback/progress/playbackPosition'
import { getTmdbImageUrl } from 'src/shared/composables/useMediaFormatters'
import { useDownloadPolling } from 'src/features/downloads/useDownloadPolling'
import { useViewingProgress } from 'src/features/playback/progress/useViewingProgress'
import {
  useNativePlayback,
  usesNativePlayback,
} from 'src/features/playback/native/useNativePlayback'
import { registerDeviceCapabilities } from 'src/shared/devices/registerDevice'
import DesktopHandoff from 'src/features/remote-control/DesktopHandoff.vue'
import HandoffDialog from 'src/features/remote-control/HandoffDialog.vue'
import { confirmPlayback } from 'src/features/remote-control/mediaHandoff'
import {
  preloadWindow,
  useDesktopContinuity,
} from 'src/features/playback/native/useDesktopContinuity'
import { getNativePlayer } from 'src/platform/nativePlayer'
import {
  checkDownloads,
  offlineItem,
  describeDownload,
} from 'src/features/downloads/offlineLibrary'
import { getPlaybackResume } from 'src/services/userMediaService'
import { localPlaybackUrl, localBookUrl } from 'src/platform/nativeOffline'
import { gameResolutionOptions } from 'src/features/gaming/sessions/gamePreferences'
import { isDesktopApp, isAndroidApp } from 'src/platform/runtime'
import NativePlaybackView from 'src/features/playback/native/NativePlaybackView.vue'
import { useStreamSwap } from 'src/features/playback/useStreamSwap'
import { usePlaybackStatus } from 'src/features/playback/usePlaybackStatus'
import { useVideoPlayerEvents } from 'src/features/playback/useVideoPlayerEvents'
import { useBookPlayback } from 'src/features/books/useBookPlayback'
import { usePlaybackTitles } from 'src/features/playback/usePlaybackTitles'
import { useNativePlaybackExtras } from 'src/features/playback/native/useNativePlaybackExtras'
import { useNativeQuality } from 'src/features/playback/native/useNativeQuality'
import {
  usePlayerControls,
  DEFAULT_TRANSCODE_OPTIONS,
  transcodeResolution,
} from 'src/features/playback/controls/usePlayerControls'
import { useGameLaunch } from 'src/features/gaming/sessions/useGameLaunch'
import { useGameParty } from 'src/features/parties/useGameParty'
import { useNextDownload } from 'src/features/downloads/useNextDownload'
import { useEpisodeNavigation } from 'src/features/playback/useEpisodeNavigation'
import { usePlaylistNavigation } from 'src/features/playback/usePlaylistNavigation'
import { playbackMetadata, usePlaybackBootstrap } from 'src/features/playback/usePlaybackBootstrap'
import { useSongIdentification } from 'src/features/playback/controls/useSongIdentification'
import { usePlaybackRetry, transportFailure } from 'src/features/playback/usePlaybackRetry'
import { useSkipMarkers } from 'src/features/playback/markers/useSkipMarkers'
import { useMediaSession } from 'src/features/playback/useMediaSession'
import { useRemoteControlReceiver } from 'src/features/remote-control/useRemoteControlReceiver'
import { usePartySync } from 'src/features/parties/usePartySync'
import { useTimeoutRegistry } from 'src/shared/composables/useTimeoutRegistry'
import { useStreamReadiness } from 'src/features/playback/useStreamReadiness'
import * as mediaService from 'src/features/library/mediaService'
import { getServerUrl } from 'src/platform/authStorage'
import 'video.js/dist/video-js.css'

const VideoPlayer = defineAsyncComponent(() =>
  import('@videojs-player/vue').then((module) => module.VideoPlayer),
)
const CustomPlayerControls = defineAsyncComponent(
  () => import('src/features/playback/controls/CustomPlayerControls.vue'),
)
const SkipOverlay = defineAsyncComponent(
  () => import('src/features/playback/markers/SkipOverlay.vue'),
)
const GameStreamView = defineAsyncComponent(
  () => import('src/features/gaming/streaming/GameStreamView.vue'),
)
const BookReader = defineAsyncComponent(() => import('src/features/books/BookReader.vue'))
const PlayStatusScreen = defineAsyncComponent(
  () => import('src/features/playback/PlayStatusScreen.vue'),
)
const ReportProblemDialog = defineAsyncComponent(
  () => import('src/features/acquisition/ReportProblemDialog.vue'),
)
const IdentifySongDialog = defineAsyncComponent(
  () => import('src/features/playback/controls/IdentifySongDialog.vue'),
)

const props = defineProps({ playbackRoute: Object, mini: Boolean })
const emit = defineEmits(['minimize', 'expand', 'dismiss', 'advance'])
const currentRoute = useRoute()
const route = {
  get meta() {
    return (props.playbackRoute || currentRoute).meta || {}
  },
  get params() {
    return (props.playbackRoute || currentRoute).params
  },
  get query() {
    return (props.playbackRoute || currentRoute).query
  },
  get path() {
    return (props.playbackRoute || currentRoute).path
  },
  get fullPath() {
    return (props.playbackRoute || currentRoute).fullPath
  },
}
const router = useRouter()
const playbackNavigation = {
  replace: (target) => (props.mini ? emit('advance', target) : router.replace(target)),
  back: () => (props.mini ? emit('dismiss') : router.back()),
}
const { t } = useI18n()
function gameSummary({ duration, fps, bytes }) {
  Notify.create({
    icon: 'mdi-gamepad-variant-outline',
    timeout: 7500,
    message: t('playPage.summaryTitle'),
    caption: t('playPage.summaryDetails', { duration, fps, data: formatFileSize(bytes) }),
    position: 'bottom',
  })
}
const authStore = useAuthStore()
const wsStore = useWebSocket()
const offlineStore = useOfflineStore()
const remoteControlStore = useRemoteControlStore()
const partyStore = usePartyStore()
const partyWs = usePartyConnection()
const playbackTimers = useTimeoutRegistry()
const { waitForHlsStreamReady } = useStreamReadiness()

// Central video-player state (session, positions, track selection, status).
// The refs below are storeToRefs-backed writable refs — they are injected into
// the player composables exactly as before, but now share a single source of
// truth instead of ~15 loose local refs. `currentAudioStreamIndex` is aliased
// to the historic `currentAudioTrackIndex` name used throughout this page.
const videoPlayerStore = useVideoPlayerStore()
const playbackRefs = storeToRefs(videoPlayerStore)
const {
  status,
  errorMessage,
  sessionId,
  playToken,
  directStreamUrl,
  playbackTargetOptions,
  transcodeStartPosition,
  streamPosition,
  videoDuration,
  duration,
  bufferedAmount,
  isPlaying,
  isSeeking,
  currentAudioStreamIndex: currentAudioTrackIndex,
  currentMediaSourceId,
} = playbackRefs

// Component-local state (DOM-near player handles + one-off UI state)
const loading = ref(true)
const contentInfo = ref(null)
const isStartingPlayback = ref(false) // Guard against duplicate startPlayback calls
let playbackGuardTimer = null
const savedTrackPreferences = ref(null)
const videoElement = ref(null)
const videoJsPlayer = ref(null)
const playerState = ref(null)
const {
  isFavorited,
  checkStatus: loadFavoriteStatus,
  toggle: toggleFavorite,
} = useFavorite(() => {
  if (!uuid.value) return null
  const typePrefix = contentType.value === 'episode' ? 'shows' : 'movies'
  // For episodes: use show_guid (grandparent) — parent_guid points to the season, not the show
  const guidToUse =
    contentType.value === 'episode' ? contentInfo.value?.show_guid || uuid.value : uuid.value
  return { typePrefix, guid: guidToUse }
})
const markers = ref(null)
const playbackPrefs = ref(null) // { skip_intro_mode, skip_outro_mode, skip_credits_mode }

const { activeIntroMarker, showSkipIntro, creditsTarget, skipAction, skipToPosition } =
  useSkipMarkers({
    markers,
    playbackPrefs,
    transcodeStartPosition,
    streamPosition,
    videoDuration,
    onSkip: (seconds) => {
      if (usingNativePlayer.value) return seekNativeMarker(seconds)
      videoPlayerStore.seek(seconds)
    },
  })
const playerWrapperRef = ref(null)

// Report problem
const showReportDialog = ref(false)

// Download status
const streamInfo = ref(null) // Stream info for admin debug panel
const offlineObjectMediaGuid = ref('')
const downloadKey = ref(null)
const playingDownload = computed(() => Boolean(downloadKey.value))
let bypassDownload = false
let localOpening = false
async function openDownload(response) {
  const id = uuid.value
  if (response.book) {
    const url = await localBookUrl(response.offlineKey, response.direct_file_url).catch(() => null)
    if (!url) return false
    if (id !== uuid.value || offlineItem(id)?.key !== response.offlineKey) {
      if (url.startsWith('blob:')) URL.revokeObjectURL(url)
      return false
    }
    openBookFile({ book_format: response.book.format, file_name: response.book.title }, url)
    return true
  }
  localOpening = true
  downloadKey.value = response.offlineKey
  try {
    if (isDesktopApp()) {
      await nativePlayer.start(id, requestedStartPosition.value, null, response.offlineKey)
      status.value = 'native-streaming'
      loading.value = false
      if (!localOnly()) {
        void loadPlaybackPreferences()
        startProgressUpdates()
      }
    } else {
      await setupStreamablePlayback(response)
    }
    if (isAndroidApp() && !localOnly() && contentType.value === 'episode' && !nextEpisodeData.value)
      void checkEpisodeNavigation()
    if (nativePlayer.state.value.error || status.value === 'error')
      throw Error('Local playback failed')
    return true
  } catch {
    downloadKey.value = null
    await nativePlayer.stop()
    return false
  } finally {
    localOpening = false
  }
}

const uuid = computed(() => {
  return route.params.id || route.params.guid || ''
})
const contentType = computed(
  () =>
    route.query.type ||
    (route.query.play_command &&
    (contentInfo.value?.episode_number != null || contentInfo.value?.media_type === 'EPISODES')
      ? 'episode'
      : 'movie'),
) // 'movie' or 'episode'
const playlistId = computed(() => route.query.playlist || route.query.playlist_id || '')
const playlistIndex = computed(() => {
  const parsed = Number.parseInt(route.query.playlist_index || '0', 10)
  return Number.isFinite(parsed) && parsed >= 0 ? parsed : 0
})

const gameParty = useGameParty({ store: partyStore, auth: authStore, uuid, contentInfo, route, t })
const { controller: partyController, guest: partyGuest, localPads } = gameParty

const {
  gameSessionId,
  gameSize,
  wsTicket,
  websocketUrl,
  gameIceServers,
  gamePlatforms,
  selectedPlatform,
  selectedResolution,
  launchGameStream,
  fetchGamePlatforms,
  nativeGame,
  matchResolution,
  stopNativeGameStream,
  toggleGameFullscreen,
} = useGameLaunch({
  userId: () => authStore.user?.guid,
  onDetached: leaveGame,
  party: gameParty,
  attachment: () =>
    route.query.session
      ? { session_id: route.query.session, mode: route.query.mode, party: route.query.party }
      : null,
  uuid,
  status,
  loading,
  errorMessage,
  t,
})

const { bookFileUrl, bookFormat, bookFileName, openBookFile } = useBookPlayback({
  status,
  loading,
})

const { identifyingSong, identifiedSong, showSongDialog, songError, handleIdentifySong } =
  useSongIdentification({
    uuid,
    transcodeStartPosition,
    streamPosition,
    t,
  })

function numericRouteQuery(name) {
  const value = Array.isArray(route.query[name]) ? route.query[name][0] : route.query[name]
  if (value === undefined || value === null || value === '') return null
  const parsed = Number(value)
  return Number.isFinite(parsed) ? parsed : null
}

function stringRouteQuery(name) {
  const value = Array.isArray(route.query[name]) ? route.query[name][0] : route.query[name]
  return value ? String(value) : ''
}

// Download polling (composable owns interval + ws subscription).
// onAvailable delegates to the store's startPlayback action (handler
// registered by this page below) instead of a forward-reference closure.
const {
  downloadProgress,
  downloadPhase,
  setDownloadState,
  start: startDownloadPolling,
  stop: stopDownloadPolling,
  reset: resetDownloadProgress,
} = useDownloadPolling({
  uuid,
  status,
  loading,
  // Games relaunch into the emulator once the ROM lands; everything else
  // resumes video playback. Same download-waiting screen for both.
  onAvailable: () => {
    if (contentType.value === 'game') return launchGameStream(selectedPlatform.value)
    // An import can finish before the one-second double-click guard expires.
    playbackTimers.clear(playbackGuardTimer)
    isStartingPlayback.value = false
    return videoPlayerStore.startPlayback()
  },
})

const {
  hasPreviousEpisode,
  hasNextEpisode,
  previousEpisodeData,
  nextEpisodeData,
  checkEpisodeNavigation,
  navigationReady,
  playPreviousEpisode,
  playNextEpisode,
  resetEpisodeNavigation,
} = useEpisodeNavigation({ uuid, contentType, router: playbackNavigation })

const cleanupAutoDownload = useNextDownload(nextEpisodeData, status, uuid)

const {
  resetPlaylistNavigation,
  checkPlaylistNavigation,
  showPlaybackNavigation,
  hasPreviousPlaybackItem,
  hasNextPlaybackItem,
  previousPlaybackItemData,
  nextPlaybackItemData,
  playPreviousPlaybackItem,
  playNextPlaybackItem,
} = usePlaylistNavigation({
  playlistId,
  playlistIndex,
  contentType,
  router: playbackNavigation,
  episodeNavigation: {
    hasPreviousEpisode,
    hasNextEpisode,
    previousEpisodeData,
    nextEpisodeData,
    playPreviousEpisode,
    playNextEpisode,
  },
})

const { contentTitle, contentSubtitle } = usePlaybackTitles(contentInfo, contentType)

const playerControlState = computed(() => ({
  videoElement: videoElement.value,
  player: videoJsPlayer.value,
  totalDuration: videoDuration.value,
  transcodeStartPosition: transcodeStartPosition.value,
  streamPosition: streamPosition.value,
  bufferedAmount: bufferedAmount.value,
  isSeeking: isSeeking.value,
  isPlaying: isPlaying.value,
}))

const mediaControlState = computed(() => ({
  contentId: uuid.value,
  contentType: contentType.value,
  title: contentTitle.value,
  subtitle: contentSubtitle.value,
  isFavorited: isFavorited.value,
  identifyingLoading: identifyingSong.value,
}))

const navigationControlState = computed(() => ({
  showEpisodeControls: showPlaybackNavigation.value,
  hasPreviousEpisode: hasPreviousPlaybackItem.value,
  hasNextEpisode: hasNextPlaybackItem.value,
  previousEpisodeData: previousPlaybackItemData.value,
  nextEpisodeData: nextPlaybackItemData.value,
}))

const streamControlState = computed(() => ({
  streamInfo: streamInfo.value,
}))

// Set once per playback bootstrap; stream swaps load their source directly
// via player.src() so the reactive binding must not fire a second load.
const videoSources = ref([])

/**
 * Whether this playback goes to the native decoder instead of the `<video>` element.
 *
 * Only the UI-negotiated shell (Android) gets here: it needs a resolved stream URL, which
 * `setupStreamablePlayback` produces below. The desktop shell resolves the stream itself
 * and is started before the play endpoint is asked at all.
 */
const nativeSurfaceRequested = ref(false)
const usingNativePlayer = computed(
  () => nativeSurfaceRequested.value || status.value === 'native-streaming',
)

/**
 * The start position this playback was asked for, in seconds.
 *
 * Kept next to `options.start_position` on purpose: the server's own `start_position` echo
 * is not the same number for a direct play, and a resume that silently starts at 0 is the
 * bug users describe as "it forgot where I was".
 */
const requestedStartPosition = ref(0)

// Load auto-skip preferences (intro/outro/credits) once per session.
const loadPlaybackPreferences = async () => {
  if (playbackPrefs.value) return
  try {
    playbackPrefs.value = await authStore.fetchPlaybackPreferences()
  } catch (e) {
    logger.warn('Failed to load playback preferences, using defaults', e)
    playbackPrefs.value = {
      skip_intro_mode: 'button',
      skip_outro_mode: 'button',
      skip_credits_mode: 'button',
    }
  }
}

const loadSavedTrackPreferences = async () => {
  const id = uuid.value
  if (savedTrackPreferences.value || !id) return
  try {
    const preferences = await mediaService.getMediaUserData(id)
    if (uuid.value === id) savedTrackPreferences.value = preferences
  } catch (error) {
    logger.debug('Failed to load saved track preferences:', error)
    if (uuid.value === id) savedTrackPreferences.value = {}
  }
}

const resolveDirectStreamUrl = (url, token, directPlay) => {
  if (url && /^http:/i.test(url.trim()) && (isDesktopApp() || isAndroidApp())) {
    throw new Error(t('auth.serverAddressInvalid'))
  }
  if (url?.startsWith('blob:') || url?.startsWith('http://') || url?.startsWith('https://')) {
    return url
  }
  if (url) return `${getServerUrl(window.location.origin)}${url}`
  return directPlay && token ? getDirectFileUrl(token) : ''
}

// Set up state for a streamable response and wait for the stream to be ready.
const setupStreamablePlayback = async (playResponse, webResume = null) => {
  const opening = nativeGeneration
  videoDuration.value = playResponse.duration || 0
  playToken.value = playResponse.token || ''
  sessionId.value = playResponse.session_id || ''
  directStreamUrl.value =
    playResponse.stream_info?.source === 'offline_file'
      ? playResponse.direct_file_url
      : resolveDirectStreamUrl(
          playResponse.direct_file_url,
          playResponse.token,
          playResponse.direct_play,
        )
  transcodeStartPosition.value = playResponse.start_position || 0
  streamPosition.value = 0
  streamInfo.value = playResponse.stream_info || null
  markers.value = playResponse.markers || null
  playbackTargetOptions.value = {
    ...(playResponse.profile_id ? { profile_id: playResponse.profile_id } : {}),
    ...(playResponse.device_guid ? { device_guid: playResponse.device_guid } : {}),
  }
  currentMediaSourceId.value =
    playResponse.media_source_id || playResponse.stream_info?.source_file?.file_guid || null

  if (playResponse.stream_info?.source !== 'offline_file') await loadPlaybackPreferences()

  // Persist audio track selected by backend so seeks reuse it
  if (playResponse.audio_track != null) {
    currentAudioTrackIndex.value = playResponse.audio_track
  }

  if (opening !== nativeGeneration) return
  // Native handover on Android. Placed here, not earlier, because everything above is the
  // page's own bookkeeping (session, token, markers, preferences) and the progress reporter
  // depends on it. Nothing below this point runs for the native path: no HLS readiness wait
  // and no browser sources, because the element they would feed never exists.
  if (nativeSurfaceRequested.value) {
    const nativeUrl = directStreamUrl.value || getPlaylistUrl(sessionId.value, playToken.value)
    if (nativeUrl && !nativeUrl.startsWith('blob:')) {
      await startNativeSurfacePlayback(playResponse, nativeUrl)
      return
    }
    // A `blob:` URL is an object URL in *this* JavaScript context (the offline store). The
    // native decoder cannot open it. That is a limitation to state, not a failure to hide:
    // the playback stays on the web player and the log says why.
    logger.info(
      '[PlayPage] Offline-Objekt-URL kann der native Player nicht öffnen; Wiedergabe im Web-Player.',
    )
  }

  const streamReady = directStreamUrl.value
    ? true
    : await waitForHlsStreamReady(sessionId.value, playToken.value)
  if (opening !== nativeGeneration) return
  if (!streamReady) {
    if (webResume != null && retryTransport({ code: 2 }, webResume, false)) return
    status.value = 'error'
    errorMessage.value = t('playPage.failedToStartPlayback')
    loading.value = false
    return
  }

  if (webResume != null) webSourceVersion.value++
  videoSources.value = [
    {
      src: directStreamUrl.value || getPlaylistUrl(sessionId.value, playToken.value),
      type: playbackMimeType(playResponse, contentInfo.value?.files),
    },
  ]
  status.value = 'streamable'
  loading.value = false
  lastPosition.value = webResume ?? requestedStartPosition.value
  startProgressUpdates()
}

/**
 * Hands a resolved stream to the native decoder (Android).
 *
 * The page has already done what the desktop shell does for itself — asked the play
 * endpoint, applied the profile's device and codec parameters, received a URL. What is left
 * is the handover.
 *
 * There is deliberately no fallback inside: if the decoder refuses the stream, the user gets
 * the reason the plugin produced, not a `<video>` element that would hide it. The one
 * exception is handled by the caller (a `blob:` URL, which native code cannot open).
 */
/**
 * A managed subtitle as a `data:` URL, for the native player.
 *
 * The player cannot fetch `/media/{guid}/subtitles/{id}/content` itself: that endpoint wants the
 * user token, while the player's data source carries the stream token — one source cannot send
 * two `Authorization` headers. Subtitles are a few kilobytes, so the text is inlined here and the
 * decoder reads it without a second credential path.
 *
 * Only a subtitle the server marks as default is taken; an item with several is a choice the
 * track menu offers once playback runs.
 */
const fetchNativeSubtitle = async () => {
  try {
    const list = await mediaService.getItemSubtitles(uuid.value)
    const chosen = Array.isArray(list) ? list.find((item) => item?.is_default) || list[0] : null
    if (!chosen?.id) return null

    const text = await mediaService.getItemSubtitleContent(uuid.value, chosen.id)
    if (typeof text !== 'string' || !text.trim()) return null

    return {
      // btoa needs latin-1; encodeURIComponent/unescape round-trips UTF-8 safely.
      dataUrl: `data:text/plain;base64,${btoa(unescape(encodeURIComponent(text)))}`,
      language: chosen.language || null,
    }
  } catch (error) {
    // A missing subtitle must never stop a film from playing.
    logger.warn('[PlayPage] Externer Untertitel nicht ladbar:', error)
    return null
  }
}

const startNativeSurfacePlayback = async (playResponse, url) => {
  await nativePlayer.subscribe()
  try {
    const subtitle = url.startsWith('file://') ? null : await fetchNativeSubtitle()
    const summary = await nativePlayer.open({
      url,
      ...(subtitle
        ? { subtitleDataUrl: subtitle.dataUrl, subtitleLanguage: subtitle.language }
        : {}),
      // No mimeType on purpose: the plugin infers it from the URL (`.m3u8` → HLS). Two
      // guesses about the same fact are two chances to disagree.
      //
      // The token has to travel as a header, not only as `?token=` in the URL: the HLS
      // playlist carries it, but the segment URLs inside the playlist do not. The web player
      // solves this with the HLS plugin's `xhr.beforeRequest` (see `setupXhrAuth` in
      // `useStreamSwap`), and a native client has to be told the same thing.
      headers: playToken.value ? { Authorization: `Bearer ${playToken.value}` } : undefined,
      startPosition: requestedStartPosition.value,
      // HLS segment zero already starts at the server's seek position.
      ...(sessionId.value && !directStreamUrl.value
        ? { streamOffset: transcodeStartPosition.value, mediaDuration: videoDuration.value }
        : {}),
      title: contentTitle.value,
      episodeTitle: contentSubtitle.value,
      startPaused: !!negotiatedOptions?.startPaused,
      itemGuid: uuid.value,
      isTranscode: Boolean(sessionId.value) && !playResponse.direct_play,
    })
    status.value = 'native-streaming'
    loading.value = false
    lastPosition.value = 0
    return summary
  } catch (error) {
    // Same rule as the desktop path: no silent fall back to the web player.
    status.value = 'error'
    errorMessage.value = String(error?.message || error)
    loading.value = false
    return null
  }
}

const prefersOfflinePlayback = () => {
  const requested = String(route.query.offline || '').toLowerCase()
  return ['1', 'true', 'yes'].includes(requested) || navigator.onLine === false
}

const localOnly = () =>
  (isAndroidApp() || isDesktopApp()) && (route.meta.localOnly === true || prefersOfflinePlayback())

const tryOfflinePlayback = async (sourceId) => {
  const id = uuid.value
  const native =
    nativeSurfaceRequested.value ||
    isDesktopApp() ||
    (isAndroidApp() && contentType.value === 'book')
  if (!native && !prefersOfflinePlayback()) return null

  if (native) {
    const item = offlineItem(id)
    if (!item || !(await checkDownloads())) return null
    if (sourceId && item.fileGuid && item.fileGuid !== sourceId) return null
    if (navigator.onLine && !localOnly() && !authStore.serverUnavailable) {
      await offlineStore.fetchManifest({ force: true })
      const entry = offlineStore.findManifestItem(id, { forDownload: true })
      if (!entry || (sourceId && entry.file_guid !== sourceId)) return null
    }
    const localUrl = await localPlaybackUrl(item.key)
    if (!localUrl || uuid.value !== id || offlineItem(id)?.key !== item.key) return null
    return {
      status: 'ready',
      direct_play: true,
      direct_file_url: localUrl,
      offlineKey: item.key,
      book: item.type === 'book' ? item : null,
      duration: contentInfo.value?.duration || item.duration || 0,
      stream_info: { source: 'offline_file' },
    }
  }

  try {
    const offlineEntry = await offlineStore.createObjectUrlForMedia(uuid.value)
    if (!offlineEntry?.url) return null
    offlineObjectMediaGuid.value = uuid.value
    const item = offlineEntry.item || {}
    return {
      status: 'ready',
      direct_play: true,
      direct_file_url: offlineEntry.url,
      duration: item.duration || contentInfo.value?.duration || 0,
      media_source_id: item.file_guid || null,
      message: 'Ready to play from offline manifest',
      stream_info: {
        source: 'offline_manifest',
        source_file: {
          file_guid: item.file_guid || null,
          file_name: item.file_name || null,
          file_size: item.file_size || null,
        },
      },
    }
  } catch (error) {
    logger.warn('[Offline] Offline playback unavailable, falling back to streaming:', error)
    return null
  }
}

// Translate a "downloading" play response into UI state and start polling.
const handleDownloadingResponse = (playResponse) => {
  status.value = 'downloading'
  setDownloadState(playResponse)
  loading.value = false
  startDownloadPolling()
}

// The shell and UI negotiate separately but share the same acquisition states.
async function handlePlayAction(response) {
  if (response.status === 'request') {
    await router.replace('/media/' + uuid.value)
  } else if (
    ['searching', 'downloading'].includes(response.status) ||
    response.availability === 'downloadable'
  ) {
    handleDownloadingResponse(response)
  } else {
    const missing =
      response.status === 'no-release' ||
      response.availability === 'missing' ||
      response.message?.includes('No releases')
    status.value = missing ? 'no-release' : 'error'
    if (response.download_phase === 'probe_failed') errorMessage.value = t('playPage.probeFailed')
    else if (!missing) errorMessage.value = response.message || t('playPage.failedToStartPlayback')
    loading.value = false
  }
}

// Map a startPlayback() error into status + errorMessage.
const handleStartPlaybackError = (err) => {
  if (err.response?.status === 503) {
    status.value = 'error'
    errorMessage.value = t('playPage.capacityReached')
  } else if (
    err.response?.data?.detail?.includes('No releases') ||
    err.response?.data?.detail?.includes('No file')
  ) {
    status.value = 'no-release'
  } else {
    status.value = 'error'
    errorMessage.value = err.response?.data?.detail || t('playPage.failedToStartPlayback')
  }
  loading.value = false
}

// Media3 stays attached while the WebView presents either player dialog.
let nativeDialog = null
let openingDialog = false
let playerDisposed = false
watch(uuid, () => nativeDialog?.hide())
onUnmounted(() => {
  playerDisposed = true
  nativeDialog?.hide()
})
function openNativeParty() {
  return openPlayerDialog(false)
}
async function openPlayerDialog(transfer) {
  if (status.value !== 'native-streaming') return
  if (transfer && (localOnly() || partyStore.isInParty)) {
    const key = localOnly() ? 'transferOffline' : 'transferParty'
    Notify.create({ message: t('playPage.nativePlayback.' + key) })
    return
  }
  const mediaId = uuid.value
  const options = transfer
    ? {
        component: HandoffDialog,
        componentProps: { guid: mediaId, position: () => nativePlayer.state.value.position },
      }
    : {
        component: PartyDialog,
        componentProps: { mediaId, mediaType: contentType.value, fromPlayer: true },
      }
  if ((await presentPlayerDialog(options)) && transfer) goBack()
}

async function presentPlayerDialog(options) {
  if (openingDialog || playerDisposed) return false
  const player = getNativePlayer()
  const surface = status.value === 'native-streaming' && !isDesktopApp()
  if (surface && (!player?.partyDialog || !nativeSurfaceRequested.value)) return false
  openingDialog = true
  let accepted = false
  const mediaId = uuid.value
  const previous = status.value
  try {
    if (surface) {
      document.body.classList.add('streamarr-player-party')
      await player.partyDialog(true)
    }
    if (playerDisposed || mediaId !== uuid.value || previous !== status.value) return false
    await new Promise((resolve) => {
      nativeDialog = Dialog.create(options)
      nativeDialog
        .onOk(() => {
          accepted = true
        })
        .onDismiss(resolve)
    })
  } catch (error) {
    logger.warn('Player dialog unavailable', error)
  } finally {
    try {
      if (surface) await player.partyDialog(false)
    } finally {
      document.body.classList.remove('streamarr-player-party')
      nativeDialog = null
      openingDialog = false
    }
  }
  return accepted && !playerDisposed && mediaId === uuid.value && previous === status.value
}

const nativePlayer = useNativePlayback({
  releaseSession: (id, token) => stopStreaming(id, token, false),
  onParty: openNativeParty,
  onAction: handleNativeAction,
  onBack: () => goBack(),
  onSeek: (seconds, paused) => restartNegotiatedStream(seconds, false, null, paused),
  onProgress: (position, duration) => {
    // `updateProgress` is created further down by `useViewingProgress`; the closure is
    // only called during playback, long after both are set up.
    updateProgressRef.current?.(position, duration)
  },
})

watch(
  () => wsStore.currentPlayback.value,
  (playing) => {
    if (playing?.isPlaying && playing.mediaGuid === uuid.value)
      void confirmPlayback(uuid.value, playing.position).catch(() => {})
  },
)
usePlaybackMarkers({
  markers,
  playingDownload,
  status,
  uuid,
  contentType,
  localOnly,
  unavailable: () => authStore.serverUnavailable,
})
const desktopSession = computed(() => (isDesktopApp() ? nativePlayer.summary.value : null))
watch(desktopSession, (session) => {
  if (session && session.item_guid === uuid.value) markers.value = session.markers ?? null
})
async function changeDesktopQuality(index) {
  const height = qualityChoices.value[index - 1]?.height
  if (switchingSurface || (index && !height)) return
  const generation = nativeGeneration
  switchingSurface = true
  try {
    await nativePlayer.restartAt(nativePlayer.state.value.position, height || null)
    if (generation === nativeGeneration) selectQuality(index)
  } catch (error) {
    if (generation === nativeGeneration) handleStartPlaybackError(error)
  } finally {
    if (generation === nativeGeneration) switchingSurface = false
  }
}
const {
  qualityChoices,
  selectedQuality,
  adaptiveHeight,
  selectQuality,
  resetQuality,
  recoveryHeight,
  loadServerQualities,
} = useNativeQuality({
  currentItem: uuid,
  canRecover: () => !playingDownload.value && !localOnly() && !partyStore.isInParty,
})
const cancelAdvance = ref(false)
// Desktop also prepares the stream itself. Only warm metadata here so
// Android and web benefit without a second encoder or a new download.
watch(
  () => {
    const playing = wsStore.currentPlayback.value
    const next = nextPlaybackItemData.value?.guid
    if (
      !next ||
      contentType.value !== 'episode' ||
      !playing?.isPlaying ||
      playing.mediaGuid !== uuid.value ||
      partyStore.isInParty ||
      cancelAdvance.value ||
      localOnly() ||
      offlineItem(next)
    )
      return null
    return preloadWindow(playing.duration || videoDuration.value, playing.position, markers.value)
      ? next
      : null
  },
  (id) => {
    if (id) void playbackMetadata(id, true).catch(() => {})
  },
)
function cancelDesktopNext() {
  cancelAdvance.value = true
  discardNext()
}
const {
  retry: desktopRetry,
  recover: recoverDesktop,
  discard: discardNext,
  prepare: prepareNext,
  ready: nextReady,
} = useDesktopContinuity({
  player: nativePlayer,
  guid: uuid,
  markers,
  recoveryHeight,
  next: () =>
    !cancelAdvance.value &&
    !partyStore.isInParty &&
    contentType.value === 'episode' &&
    nextPlaybackItemData.value?.guid,
  downloaded: (id) => !!offlineItem(id),
  enabled: () =>
    isDesktopApp() && status.value === 'native-streaming' && !localOnly() && !switchingSurface,
  release: (id, token) => stopStreaming(id, token, false),
  fail: (message) => {
    errorMessage.value = message || t('playPage.nativePlayback.interrupted')
    loading.value = false
    status.value = 'error'
    void nativePlayer.stop()
  },
})

function handleNativeAction({ action, index, position, paused }) {
  if (!nativeSurfaceRequested.value || switchingSurface) return
  if (action === 'handoff') return openPlayerDialog(true)
  if (action === 'previousItem' && hasPreviousPlaybackItem.value) return playPreviousPlaybackItem()
  if (action === 'nextItem' && hasNextPlaybackItem.value) return playNextPlaybackItem()
  if (action === 'cancel') cancelAdvance.value = true
  if (action === 'next' && hasNextPlaybackItem.value) return onVideoEnded()
  if (
    action === 'quality' &&
    Number.isInteger(index) &&
    index >= 0 &&
    index <= qualityChoices.value.length &&
    Number.isFinite(position)
  ) {
    return restartNegotiatedStream(position, false, { index, paused })
  }
}

const recovery = usePlaybackRetry(uuid)
const webSourceVersion = ref(0)
let negotiatedOptions = null
let nativeGeneration = 0
let fallbackTried = false
let switchingSurface = false

function invalidateSurface() {
  recovery.cancel()
  nativeGeneration++
  downloadKey.value = null
  bypassDownload = false
  cancelAdvance.value = false
  resetQuality()
  negotiatedOptions = null
  fallbackTried = switchingSurface = false
}

function handleBrowserEnd() {
  if (!recovery.waiting.value && !switchingSurface && !videoJsPlayer.value?.error?.())
    void onVideoEnded()
}

function retryTransport(error, seconds, paused) {
  if (!negotiatedOptions || localOnly() || playingDownload.value || !transportFailure(error))
    return false
  return recovery.schedule(() => restartNegotiatedStream(seconds, false, null, paused, true))
}

async function restartNegotiatedStream(
  seconds,
  fallback = false,
  change = null,
  paused = false,
  recovering = false,
) {
  if (!negotiatedOptions || switchingSurface) return
  if (!recovering) recovery.cancel()
  const generation = nativeGeneration
  const item = uuid.value
  const options = { ...negotiatedOptions, start_position: seconds }
  if (nativeSurfaceRequested.value) options.startPaused = change?.paused ?? paused
  if (change) {
    const level = change.automatic
      ? { height: adaptiveHeight.value }
      : qualityChoices.value[change.index - 1]
    if (level) {
      options.resolution = transcodeResolution(level.height)
      options.client_max_resolution = level.height === 2160 ? '4k' : level.height + 'p'
    } else {
      delete options.resolution
      delete options.client_max_resolution
    }
  }
  if (fallback) {
    fallbackTried = true
    Object.assign(options, {
      video_codec: 'h264',
      audio_codec: 'aac',
      supported_video_codecs: 'h264',
      supported_audio_codecs: 'aac',
      supported_containers: 'mp4',
    })
  }
  switchingSurface = true
  try {
    requestedStartPosition.value = seconds
    if (currentMediaSourceId.value) options.media_source_id = currentMediaSourceId.value
    if (sessionId.value && playToken.value) {
      await stopStreaming(sessionId.value, playToken.value, false).catch(() => {})
    }
    if (generation !== nativeGeneration) return
    const response = await startUnifiedPlayback(item, options)
    if (generation !== nativeGeneration) {
      if (response.session_id) await stopStreaming(response.session_id, response.token, false)
      return
    }
    if (!response.session_id && !response.direct_file_url && !response.direct_play)
      throw new Error(t('playPage.failedToStartPlayback'))
    negotiatedOptions = options
    if (change && !change.automatic) {
      selectQuality(change.index)
    }
    await setupStreamablePlayback(response, nativeSurfaceRequested.value ? null : seconds)
  } catch (error) {
    if (generation !== nativeGeneration) return
    if (recovering && retryTransport(error, seconds, paused)) return
    if (nativeSurfaceRequested.value) await nativePlayer.stop()
    handleStartPlaybackError(error)
  } finally {
    if (generation === nativeGeneration) switchingSurface = false
  }
}

watch(
  () => nativePlayer.state.value.error,
  (error) => {
    if (!error || localOpening || !usingNativePlayer.value) return
    if (playingDownload.value && !localOnly() && !authStore.serverUnavailable && !bypassDownload) {
      const id = uuid.value
      const position = nativePlayer.state.value.position || requestedStartPosition.value
      bypassDownload = true
      downloadKey.value = null
      void nativePlayer.stop().then(() => {
        if (id !== uuid.value) return
        isStartingPlayback.value = false
        void startPlayback(position)
      })
      return
    }
    if (isDesktopApp()) {
      if (recoverDesktop()) return
      errorMessage.value = error
      loading.value = false
      status.value = 'error'
      return
    }
    if (localOnly()) nativePlayer.stop()
    const { errorCode, httpStatus, position } = nativePlayer.state.value
    // Media3 ERROR_CODE_IO_NETWORK_CONNECTION_TIMEOUT. Do not retry
    // authorization, unsupported media or an offline device at a lower quality.
    if (
      errorCode === 2002 &&
      negotiatedOptions &&
      !switchingSurface &&
      navigator.onLine !== false &&
      !httpStatus &&
      recoveryHeight()
    ) {
      return restartNegotiatedStream(position ?? requestedStartPosition.value, false, {
        automatic: true,
        paused: nativePlayer.state.value.paused,
      })
    }
    if (
      !switchingSurface &&
      retryTransport(
        { errorCode, httpStatus },
        position ?? requestedStartPosition.value,
        nativePlayer.state.value.paused,
      )
    )
      return
    if (
      negotiatedOptions &&
      !switchingSurface &&
      !fallbackTried &&
      errorCode >= 4001 &&
      errorCode <= 4005
    ) {
      return restartNegotiatedStream(position || requestedStartPosition.value, true)
    }
    errorMessage.value = httpStatus ? t('playPage.sourceHttpError', { code: httpStatus }) : error
    loading.value = false
    status.value = 'error'
  },
)

function seekNativeMarker(seconds) {
  if (isDesktopApp() && videoDuration.value > 0 && seconds >= videoDuration.value - 25)
    prepareNext(true)
  if (seconds >= videoDuration.value && videoDuration.value > 0) {
    if (isDesktopApp() && (!hasNextPlaybackItem.value || cancelAdvance.value))
      return nativePlayer.seek(seconds)
    return onVideoEnded()
  }
  return nativePlayer.seek(seconds)
}

watch(
  () => nativePlayer.state.value,
  (state) => {
    if (
      !usingNativePlayer.value ||
      !state.loaded ||
      switchingSurface ||
      state.itemGuid !== uuid.value
    )
      return
    if (isDesktopApp() && state.duration > 0) videoDuration.value = state.duration
    streamPosition.value = Math.max(0, state.position - transcodeStartPosition.value)
  },
)
watch(
  () => nativePlayer.state.value.ended,
  (ended) => {
    if (
      ended &&
      !nativePlayer.state.value.error &&
      !recovery.waiting.value &&
      usingNativePlayer.value &&
      !switchingSurface &&
      nativePlayer.state.value.itemGuid === uuid.value
    ) {
      if (localOnly()) goBack()
      else {
        void onVideoEnded()
      }
    }
  },
)

const nativeSkip = computed(() => {
  if (!usingNativePlayer.value || !nativePlayer.state.value.loaded) return null
  return skipAction(t) ?? ['', 0]
})
watch(nativeSkip, (action) => {
  if (nativeSurfaceRequested.value && action)
    getNativePlayer()
      ?.skipAction?.(...action)
      .catch((e) => logger.debug('Skip button unavailable', e))
})

const nativePlaybackHint = computed(() =>
  isAndroidApp() ? t('playPage.nativePlayback.hintAndroid') : '',
)
const updateProgressRef = { current: null }

// Report native mpv state through the same device channel as the web player.
// Throttle by integer position/state so per-frame native events do not flood it.
const nativeView = ref(null)
const nativeVolume = ref(null)
const playbackStatus = usePlaybackStatus({
  wsStore,
  uuid,
  contentType,
  contentInfo,
  nativeState: nativePlayer.state,
  nativeVolume,
})

/**
 * mpv's track list, read when a native playback starts.
 *
 * Read *after* the player reported the file loaded, not before: mpv fills its
 * track list while opening the file, and asking too early returns the previous
 * file's tracks or none at all. That is why this is a `watch` on the loaded flag
 * rather than a call in `startNativePlayback`.
 */
const webControls = ref(null)
const nativeTracks = ref(null)

watch(
  () => nativePlayer.state.value.loaded,
  async (loaded) => {
    if (!loaded) {
      nativeTracks.value = null
      return
    }
    try {
      nativeTracks.value = await nativePlayer.fetchTracks()
    } catch (error) {
      // Not fatal: playback continues, only the selection panel stays hidden.
      logger.warn('Tonspuren konnten nicht gelesen werden:', error)
      nativeTracks.value = null
    }
  },
)

/** Switches mpv's audio track. `null` restores mpv's own choice. */
/**
 * The transport controls of the native panel.
 *
 * Each one is a command to the shell, because the shell owns the player: this page has no media
 * element to read a position from or write a pause to. Fullscreen reuses the existing handler
 * rather than growing a second way to do the same thing.
 */
const onNativeTogglePause = async () => {
  await nativePlayer.setPaused(!nativePlayer.state.value.paused)
}

const onNativeSeek = async (seconds) => {
  await nativePlayer.seek(seconds, true)
}

function handleTvPlayback(event) {
  if (event.defaultPrevented || document.querySelector('.q-dialog__inner,.q-menu')) return
  const native = status.value === 'native-streaming'
  if (!native && status.value !== 'streamable') return
  const action = event.detail
  if (!['play', 'pause', 'toggle', 'stop', 'rewind', 'forward'].includes(action)) return
  event.preventDefault()
  if (action === 'stop') return goBack()
  if (action === 'rewind' || action === 'forward') {
    const seconds = action === 'rewind' ? -10 : 10
    if (native) return onNativeSeek(seconds)
    return handleSeek(
      Math.max(
        0,
        (videoJsPlayer.value?.currentTime?.() || 0) + transcodeStartPosition.value + seconds,
      ),
    )
  }
  if (native)
    return action === 'toggle' ? onNativeTogglePause() : nativePlayer.setPaused(action === 'pause')
  if (action === 'toggle' || (action === 'play') !== isPlaying.value) togglePlayPause()
}
onMounted(() => document.addEventListener('streamarr-tv', handleTvPlayback))
onUnmounted(() => document.removeEventListener('streamarr-tv', handleTvPlayback))

const onSelectAudioTrack = async (trackId) => {
  await nativePlayer.selectAudioTrack(trackId)
  // Re-read so the panel shows what mpv actually selected, not what was asked
  // for — mpv may refuse, and showing the request would hide that.
  nativeTracks.value = await nativePlayer.fetchTracks().catch(() => nativeTracks.value)
}

/** Switches mpv's subtitle track, or turns subtitles off with `null`. */
const onSelectSubtitleTrack = async (trackId) => {
  await nativePlayer.selectSubtitleTrack(trackId)
  nativeTracks.value = await nativePlayer.fetchTracks().catch(() => nativeTracks.value)
}

const startPlayback = async (recoveryPosition = null) => {
  if (isStartingPlayback.value) return
  isStartingPlayback.value = true
  const generation = nativeGeneration
  const id = uuid.value

  try {
    // Keep the server's record of this device honest (codecs, containers, max resolution).
    // Fire-and-forget on purpose: the play request below carries the same codecs as query
    // parameters, so a slow or failing registration must never delay the film. It runs once
    // per session and device.
    registerDeviceCapabilities()

    const options = { ...DEFAULT_TRANSCODE_OPTIONS }
    const routeProfileId = stringRouteQuery('profile_id')
    const routeDeviceGuid = stringRouteQuery('device_guid')
    const routeMediaSourceId = stringRouteQuery('media_source_id')
    const routeStartPosition = Number.isFinite(recoveryPosition)
      ? recoveryPosition
      : numericRouteQuery('t')
    const routeAudioTrack = numericRouteQuery('audio_stream_index')
    const routeSubtitleStreamIndex = numericRouteQuery('subtitle_stream_index')

    if (routeProfileId) {
      options.profile_id = routeProfileId
    }
    if (routeDeviceGuid) {
      options.device_guid = routeDeviceGuid
    }
    if (routeMediaSourceId) {
      options.media_source_id = routeMediaSourceId
    }
    if (routeStartPosition !== null && routeStartPosition >= 0) {
      options.start_position = routeStartPosition
    } else if (lastPosition.value > 0) {
      options.start_position = lastPosition.value
    }
    requestedStartPosition.value = Number(options.start_position) || 0
    await loadSavedTrackPreferences()
    if (generation !== nativeGeneration || id !== uuid.value) return
    if (routeAudioTrack !== null && routeAudioTrack >= 0) {
      options.audio_track = routeAudioTrack
      currentAudioTrackIndex.value = routeAudioTrack
    } else if (savedTrackPreferences.value?.selected_audio_track_index != null) {
      options.audio_track = savedTrackPreferences.value.selected_audio_track_index
      currentAudioTrackIndex.value = savedTrackPreferences.value.selected_audio_track_index
    }
    if (routeSubtitleStreamIndex !== null && routeSubtitleStreamIndex >= 0) {
      options.subtitle_stream_index = routeSubtitleStreamIndex
    }

    // Native playback: the video is decoded by a native player, never by a `<video>`
    // element.
    //
    // Two shells reach it in two ways, and the adapter declares which one this is:
    //  • `negotiation: 'shell'` (desktop) — the shell asks the play endpoint itself, so it
    //    starts *before* the page does. Calling the play endpoint here as well would open a
    //    second session for one playback.
    //  • `negotiation: 'ui'` (Android) — Kotlin has no device identity, no token and no
    //    server URL, so the page resolves the stream below and hands the URL over.
    //
    // It is deliberately *after* the download check below, so an item that is still
    // downloading keeps showing the download screen and reaches this point again through
    // the polling callback once it is available.
    const native = getNativePlayer()
    const wantsNative = usesNativePlayback({
      isDesktop: isDesktopApp(),
      isAndroid: isAndroidApp(),
      contentType: contentType.value,
    })
    nativeSurfaceRequested.value = wantsNative && native?.negotiation === 'ui'

    const offlineResponse =
      !bypassDownload &&
      (wantsNative || contentType.value === 'book' || prefersOfflinePlayback()) &&
      (await tryOfflinePlayback(routeMediaSourceId).catch(() => null))
    if (id !== uuid.value || generation !== nativeGeneration) return
    if (offlineResponse?.offlineKey) {
      if (await openDownload(offlineResponse)) return
      if (id !== uuid.value || localOnly()) return
      bypassDownload = true
    } else if (offlineResponse && contentType.value !== 'book') {
      await setupStreamablePlayback(offlineResponse)
      return
    }

    if (wantsNative && native?.negotiation === 'shell') {
      await startNativePlayback(recoveryPosition, generation)
      return
    }

    if (nativeSurfaceRequested.value) {
      options.direct_file_seek = true
      void loadServerQualities()
      fallbackTried = false
    }
    negotiatedOptions = options
    const playResponse = await startUnifiedPlayback(id, options)
    if (id !== uuid.value || generation !== nativeGeneration) {
      if (playResponse.session_id)
        await stopStreaming(playResponse.session_id, playResponse.token, false)
      return
    }

    if (playResponse.book_tracks?.length && playResponse.audio_only) {
      const [{ useAudioPlayerStore }, { getBookViewingHistory }] = await Promise.all([
        import('src/features/music/audioPlayer'),
        import('src/services/mediaComponentsService'),
      ])
      const history = await getBookViewingHistory(id).catch(() => null)
      if (id !== uuid.value || generation !== nativeGeneration) return
      const player = useAudioPlayerStore()
      void player.playBook(id, playResponse, history?.items?.[0])
      goBack()
      return
    }

    // Book files: open in BookReader directly
    if (playResponse.book_only && playResponse.token) {
      openBookFile(playResponse)
      return
    }

    if (
      playResponse.status === 'ready' ||
      ['streamable', 'available'].includes(playResponse.availability)
    ) {
      await setupStreamablePlayback(playResponse)
    } else {
      await handlePlayAction(playResponse)
    }
  } catch (err) {
    if (generation === nativeGeneration) handleStartPlaybackError(err)
  } finally {
    if (generation === nativeGeneration) {
      playbackTimers.clear(playbackGuardTimer)
      playbackGuardTimer = playbackTimers.schedule(() => {
        if (generation === nativeGeneration) isStartingPlayback.value = false
      }, 1000)
    }
  }
}

/**
 * Starts playback through the shell's own player.
 *
 * The shell asks the play endpoint, applies the profile's address pin and starts mpv, so
 * the page does not build a stream URL at all. Progress reporting still goes through
 * `useViewingProgress`, so both paths share one definition of "watched".
 */
const restartNativePlayback = async () => {
  // The stored position is ignored on purpose: the user asked to start over, and
  // passing `0` is how the shell is told so.
  if (playingDownload.value) return nativePlayer.seek(0)
  if (nativeSurfaceRequested.value) {
    if (negotiatedOptions) return restartNegotiatedStream(0)
    return nativePlayer.seek(0)
  }
  await nativePlayer.restartAt(0)
}

const startNativePlayback = async (recoveryPosition, generation) => {
  const override = Number.isFinite(recoveryPosition) ? recoveryPosition : numericRouteQuery('t')
  try {
    nativePlayer.state.value = { ...nativePlayer.state.value, error: null }
    void loadServerQualities()
    void loadPlaybackPreferences()
    const requestedId = uuid.value
    await nextReady(requestedId)
    if (requestedId !== uuid.value || generation !== nativeGeneration) return null
    const result = await nativePlayer.start(requestedId, override ?? null)
    if (requestedId !== uuid.value || generation !== nativeGeneration) return null
    if (result?.play_action) {
      await handlePlayAction(result.play_action)
      return null
    }
    status.value = 'native-streaming'
    loading.value = false
    lastPosition.value = 0
    // The same reporter the web path uses; only the position source differs.
    startProgressUpdates()
    return result
  } catch (error) {
    if (generation !== nativeGeneration) return null
    // No silent fallback to a `<video>` element: that would hide exactly the failures
    // that matter (missing mpv, blocked address, refused stream) and would ship a
    // playback path the plan excludes. The shell's message already says what to do.
    status.value = 'error'
    errorMessage.value = String(error?.message || error)
    loading.value = false
    return null
  }
}

// Expose startPlayback as a store action so download-polling / bootstrap can
// trigger it without threading a forward-reference closure through composables.
videoPlayerStore.registerStartPlaybackHandler(startPlayback)

// Poll for download status (handled by useDownloadPolling composable above)

const { setupMediaSession } = useMediaSession({
  contentInfo,
  contentType,
  videoJsPlayer,
  playNextEpisode: playNextPlaybackItem,
  playPreviousEpisode: playPreviousPlaybackItem,
  getTmdbImageUrl,
})

const { subscribe: subscribeRemoteControl, unsubscribe: unsubscribeRemoteControl } =
  useRemoteControlReceiver({
    wsStore,
    videoJsPlayer,
    nativePlayer,
    async onTrackOptions({ audio_track: audio, subtitle_track: subs }) {
      if (nativePlayer?.state?.value?.active) {
        if (Number.isInteger(audio)) await onSelectAudioTrack(audio)
        if (Number.isInteger(subs)) await onSelectSubtitleTrack(subs < 0 ? null : subs)
      } else {
        if (Number.isInteger(audio)) webControls.value?.selectAudioTrack(audio)
        if (Number.isInteger(subs)) webControls.value?.selectSubtitle(subs)
      }
    },
    onNativeVolume: (value) => nativeView.value?.reflectVolume(value),
    router: playbackNavigation,
    remoteControlStore,
    transcodeStartPosition,
    onSeek: (position) => videoPlayerStore.seek(position),
    playNextEpisode: playNextPlaybackItem,
    playPreviousEpisode: playPreviousPlaybackItem,
  })
// Media3 reports absolute episode time, including the server seek offset.
const nativePartyPlayer = {
  currentTime: () => nativePlayer.state.value.position,
  paused: () => nativePlayer.state.value.paused,
  play: () => nativePlayer.setPaused(false),
  pause: () => nativePlayer.setPaused(true),
  playbackRate: (rate) => {
    if (rate == null) return nativePlayer.state.value.rate || 1
    if (isDesktopApp()) return nativePlayer.setTrackProperty('speed', rate)
    return getNativePlayer()?.partyRate?.(rate)
  },
}
const partySync = usePartySync({
  partyStore,
  partyWs,
  videoJsPlayer: computed(() =>
    usingNativePlayer.value ? nativePartyPlayer : videoJsPlayer.value,
  ),
  uuid,
  contentType,
  transcodeStartPosition: computed(() =>
    usingNativePlayer.value ? 0 : transcodeStartPosition.value,
  ),
  onSeek: (position) => videoPlayerStore.seek(position),
})

watch(
  [() => partyStore.activeParty?.guid, () => nativePlayer.state.value.loaded, usingNativePlayer],
  ([partyId, loaded, native]) => {
    if (!native || !loaded || !partyId) return
    partySync.attachToPlayer(nativePartyPlayer)
    if (partyStore.isHost) partySync.pushPlayerState(nativePartyPlayer, !nativePartyPlayer.paused())
    else partySync.requestLateJoinerSync()
  },
)
watch(nativePlayer.state, (state, previous) => {
  if (!usingNativePlayer.value || !state.loaded || switchingSurface || !partyStore.isInParty) return
  if (!partyStore.isHost && !partyStore.activeParty?.allow_control) return
  if (
    state.paused !== previous.paused ||
    state.rate !== previous.rate ||
    Math.abs(state.position - previous.position) > 2
  ) {
    partySync.pushPlayerState(nativePartyPlayer, !state.paused)
  }
})

// Viewing-progress (load resume, periodic updates, save on unload)
const progress = useViewingProgress({
  uuid,
  downloadKey,
  contentType,
  playlistId,
  playlistIndex,
  authStore,
  partySync,
  videoJsPlayer,
  contentInfo,
  videoDuration,
  duration,
  sessionId,
  playToken,
  transcodeStartPosition,
})
const {
  lastPosition,
  loadViewingHistory,
  updateProgress,
  saveProgressOnUnload,
  startProgressUpdates,
  stopProgressUpdates,
} = progress

// After `useViewingProgress`, not before it: this line used to sit above the destructuring,
// which puts `updateProgress` in its temporal dead zone and throws
// `ReferenceError: Cannot access 'updateProgress' before initialization` inside `setup`.
// The page then never mounted — the play button looked like it did nothing, with an empty
// app log, and the same fault was visible in the web bundle as a minified TDZ error.
// Nothing else about the order matters: the native player only calls the reporter during
// playback, long after both exist.
updateProgressRef.current = updateProgress

const remoteGame = ref(null)
const { checkContent: checkServerContent } = usePlaybackBootstrap({
  uuid,
  contentType,
  router: playbackNavigation,
  contentInfo,
  videoDuration,
  status,
  loading,
  errorMessage,
  launchGameStream,
  fetchGamePlatforms,
  joiningGame: () => Boolean(route.query.session),
  remoteGame: () => remoteGame.value,
  selectedResolution,
  checkEpisodeNavigation,
  checkPlaylistNavigation,
  loadFavoriteStatus,
  loadSavedTrackPreferences,
  loadViewingHistory,
  startPlayback,
  resetDownloadProgress,
  startDownloadPolling,
  t,
})

// Stream-source swap helpers (Tier-3 seek, audio-track switch, quality switch)
const { isPositionBuffered, setupXhrAuth, swapStreamSource } = useStreamSwap({
  videoJsPlayer,
  playToken,
  sessionId,
  uuid,
  transcodeStartPosition,
  streamPosition,
  currentAudioTrackIndex,
  currentMediaSourceId,
  playbackTargetOptions,
  directStreamUrl,
  isSeeking,
  onSwapError: () => {
    status.value = 'error'
    errorMessage.value = t('playPage.failedToStartPlayback')
  },
})

// Player event handlers (mounted/ready/timeupdate/ended/pause)
// Direct files have a play token but no HLS session. Keep the preview route
// separate from session cleanup and playback heartbeats.
const previewSession = computed(() => {
  const desktop = desktopSession.value
  if (desktop) return desktop.session_id || (desktop.play_token ? 'direct' : '')
  return sessionId.value || (directStreamUrl.value && playToken.value ? 'direct' : '')
})
const { onPlayerMounted, onPlayerReady, onTimeUpdate, onVideoEnded, trickplayManifest } =
  useVideoPlayerEvents({
    videoJsPlayer,
    playerState,
    videoElement,
    playToken: computed(() => desktopSession.value?.play_token || playToken.value),
    sessionId: previewSession,
    playbackRefs,
    progress,
    playbackStatus,
    contentType,
    uuid,
    partySync,
    setupXhrAuth,
    onPlayerError: (error) => {
      if (isSeeking.value) return
      if (retryTransport(error, transcodeStartPosition.value + streamPosition.value, false)) return
      logger.error('Player error:', error)
      status.value = 'error'
      errorMessage.value = error?.message || t('playPage.failedToStartPlayback')
    },
    setupMediaSession,
    navigationReady: () => playlistId.value || navigationReady(),
    onPlaybackFinished: () => {
      if (isDesktopApp()) goBack()
    },
    onCompleted: cleanupAutoDownload,
    shouldAutoAdvanceOnEnded: () =>
      !cancelAdvance.value && (contentType.value === 'episode' || !!playlistId.value),
    playNextEpisode: playNextPlaybackItem,
  })

const { desktopSprites, desktopNext } = useNativePlaybackExtras({
  trickplayManifest,
  previewSession,
  cancelAdvance,
  navigationControlState,
  contentType,
  uuid,
  qualityChoices,
  selectedQuality,
  sessionId,
  nativePlayer,
  nativeSurfaceRequested,
})

// Navigation
async function disconnectNativeGame() {
  await stopNativeGameStream({ release: false })
  status.value = 'idle'
  leaveGame()
}

function leaveGame() {
  // A direct Android link can have no previous in-app entry. A cancelled
  // system Back can also have already moved the WebView's history cursor.
  if (!window.history.state?.back || window.history.state.current !== route.fullPath) {
    return router.replace('/')
  }
  router.back()
}

const goBack = () => {
  playbackNavigation.back()
}

// Trust the actual decoder over the last WebSocket heartbeat. A delayed
// command must never replace a different episode, group or game.
function currentVideo(id) {
  if (
    !id ||
    id !== uuid.value ||
    playerDisposed ||
    openingDialog ||
    loading.value ||
    isSeeking.value ||
    localOnly() ||
    partyStore.isInParty ||
    !['episode', 'movie', 'video'].includes(contentType.value)
  )
    return null
  if (status.value === 'native-streaming') {
    const state = nativePlayer.state.value
    if (!state.active || !state.loaded || state.ended || state.itemGuid !== id) return null
    return {
      paused: state.paused,
      position: state.position,
      seconds: state.duration || videoDuration.value,
    }
  }
  const player = videoJsPlayer.value
  if (status.value !== 'streamable' || !player || player.isDisposed?.() || player.ended())
    return null
  const seconds = videoDuration.value || duration.value
  return {
    paused: player.paused(),
    position: realPlayerTime(player, transcodeStartPosition, seconds),
    seconds,
  }
}

async function switchVideoToGame(id, current) {
  const video = currentVideo(id)
  if (!video) return false
  const confirmed =
    video.paused === false &&
    (await presentPlayerDialog({
      title: t('playPage.remoteGameTitle'),
      message: t('playPage.remoteGamePrompt'),
      ok: { label: t('playPage.play'), noCaps: true },
      cancel: { label: t('common.cancel'), noCaps: true, flat: true },
      focus: 'cancel',
    }))
  const point = currentVideo(id)
  if (!current() || !point || (!confirmed && (!video.paused || !point.paused))) return false
  const saved = await updateProgress(point.position, point.seconds, {
    uuid: id,
    eventName: 'stop',
    isPaused: point.paused,
  })
  if (!saved) Notify.create({ type: 'warning', message: t('playPage.remoteGameSaveFailed') })
  const latest = currentVideo(id)
  return !!(saved && current() && latest && (confirmed || latest.paused))
}
onBeforeUnmount(remoteControlStore.registerGameSwitch(switchVideoToGame))

// Player picked a platform/version: launch it. If its ROM isn't downloaded
// yet the backend starts acquisition (409 → status 'downloading'); reuse the
// same download-waiting screen + polling as movies/episodes.
const launchResolutions = computed(() =>
  gameResolutionOptions(t, { desktop: isDesktopApp(), android: isAndroidApp() }),
)
const onSelectPlatform = async (platform) => {
  if (loading.value) return
  await launchGameStream(platform)
  if (status.value === 'downloading') startDownloadPolling()
}

const searchReleases = () => {
  if (contentType.value === 'episode') {
    router.push(`/shows/episodes/${uuid.value}/releases`)
  } else {
    router.push(`/movies/${uuid.value}/releases`)
  }
}

// Reset state for new content
const resetState = () => {
  loading.value = true
  // Reset session/positions/status held in the video-player store
  videoPlayerStore.reset()
  contentInfo.value = null
  lastPosition.value = 0
  resetDownloadProgress()
  if (offlineObjectMediaGuid.value) {
    offlineStore.releaseObjectUrl(offlineObjectMediaGuid.value)
    offlineObjectMediaGuid.value = ''
  }
  savedTrackPreferences.value = null
  videoSources.value = []
  videoJsPlayer.value = null
  playerState.value = null
  videoElement.value = null
  invalidateSurface()
  isStartingPlayback.value = false // Reset playback guard
  resetEpisodeNavigation()
  resetPlaylistNavigation()
  isFavorited.value = false

  // Clear any existing intervals
  stopProgressUpdates()
  stopDownloadPolling()
}

// Watch for route changes (e.g., when navigating to next episode)
watch(
  () => route.params.id,
  (newId, oldId) => {
    if (newId && newId !== oldId) {
      cancelAdvance.value = false
      const switchingToGame = contentType.value === 'game'
      // Stop current streaming session before loading new content
      if (sessionId.value && playToken.value) {
        stopStreaming(sessionId.value, playToken.value, !switchingToGame).catch((e) =>
          logger.debug('Failed to stop previous stream:', e.message),
        )
      }
      if (nativePlayer.state.value.active || desktopSession.value?.session_id) {
        // The native player knows its own position; asking it is the only way to report a
        // stop that is accurate to the second the user actually left.
        void stopNativeAndSave(oldId, switchingToGame)
      } else if (!switchingToGame && videoJsPlayer.value && duration.value > 0) {
        updateProgress(
          realPlayerTime(
            videoJsPlayer.value,
            transcodeStartPosition,
            videoDuration.value || duration.value || 0,
          ),
          videoDuration.value || duration.value,
          { eventName: 'stop', uuid: oldId },
        )
      }
      resetState()
      checkContent()
    }
  },
)

// Capture the original item and grant before a route change clears the player.
async function stopNativeAndSave(id, alreadySaved = false) {
  const state = nativePlayer.state.value
  const guid = state.itemGuid || id
  const key = downloadKey.value
  const seconds = state.duration || videoDuration.value || duration.value
  const report = await nativePlayer.stop()
  const position =
    report?.position ?? report?.position_seconds ?? (key && state.loaded ? state.position : null)
  if (!alreadySaved && position > 0) {
    await updateProgress(position, seconds, { eventName: 'stop', uuid: guid, downloadKey: key })
  }
}

async function checkContent() {
  if (!localOnly()) {
    if (contentType.value === 'game') {
      remoteGame.value = remoteControlStore.takeRemoteGame(uuid.value)
    }
    await checkServerContent()
    // A cached title can still play when Wi-Fi is up but the server is down.
    if (!authStore.serverUnavailable || status.value !== 'error' || !offlineItem(uuid.value)) return
  }
  nativeSurfaceRequested.value = isAndroidApp()
  const item = offlineItem(uuid.value)
  if (item) {
    const info = await describeDownload(item)
    const start = numericRouteQuery('t')
    const resume =
      start === null && item.type !== 'book'
        ? await getPlaybackResume(item.guid, item.type, { localOnly: true })
        : null
    if (playerDisposed || uuid.value !== item.guid || offlineItem(item.guid)?.key !== item.key)
      return
    contentInfo.value = info
    requestedStartPosition.value = Math.max(0, start ?? resume?.progress_seconds ?? 0)
    const response = await tryOfflinePlayback().catch(() => null)
    if (response && (await openDownload(response))) return
  }
  loading.value = false
  status.value = 'error'
  errorMessage.value = t('mediaDetail.emptyDownloads')
}

// Lifecycle
onMounted(() => {
  checkContent()
  if (localOnly()) return

  // Initialize Party (WS connection, host media patch, host sync responder)
  if (contentType.value !== 'game' && partyStore.activeParty?.media_type !== 'game')
    partySync.initialize()

  // Add beforeunload listener
  window.addEventListener('beforeunload', saveProgressOnUnload)

  // Listen for remote control commands
  subscribeRemoteControl()

  // Regular progress updates
  startProgressUpdates()
})

// === Custom Player Controls Handlers ===

// Stream-source swap helpers (isPositionBuffered, abortPendingHlsRequests,
// setupXhrAuth, swapStreamSource) come from useStreamSwap composable above.

// Handle seek request from custom controls
// 3-tier seek strategy:
//   1. Client has data buffered → instant seek (no network)
//   2. Server has transcoded segments → let Video.js fetch them
//   3. Neither → start a new transcode at the target position
const {
  handleSeek,
  handleAudioTrackChange,
  handleQualityChange,
  togglePlayPause,
  toggleMute,
  setVolume,
  toggleFullscreen,
} = usePlayerControls({
  videoJsPlayer,
  playerWrapperRef,
  isPlaying,
  isSeeking,
  transcodeStartPosition,
  currentAudioTrackIndex,
  currentMediaSourceId,
  directStreamUrl,
  sessionId,
  playToken,
  swapStreamSource,
  isPositionBuffered,
})

// Expose the 3-tier seek as a store action; remote-control, party sync
// and skip-markers call videoPlayerStore.seek() instead of a forward-reference
// closure over handleSeek.
videoPlayerStore.registerSeekHandler((seconds) =>
  usingNativePlayer.value ? nativePlayer.seek(seconds) : handleSeek(seconds),
)

onUnmounted(() => {
  playbackTimers.clearAll()

  // Stop download polling — the composable's WS subscription would otherwise
  // survive unmount and resume playback against a torn-down page.
  stopDownloadPolling()

  // Remove beforeunload listener
  window.removeEventListener('beforeunload', saveProgressOnUnload)

  // Exit fullscreen if still active
  if (document.fullscreenElement) {
    const exit = document.exitFullscreen || document.webkitExitFullscreen
    if (exit) exit.call(document)
  }

  // Remove remote control listener
  unsubscribeRemoteControl()

  if (offlineObjectMediaGuid.value) {
    offlineStore.releaseObjectUrl(offlineObjectMediaGuid.value)
    offlineObjectMediaGuid.value = ''
  }

  // Release the native decoder. On Android the video lives in its own surface, so unmounting
  // the page without this leaves it drawing over whatever comes next — and its last position
  // is what the server should remember.
  if (nativePlayer.state.value.active || desktopSession.value?.session_id) {
    void stopNativeAndSave(uuid.value)
  }

  // Stop streaming session and cleanup resources
  if (sessionId.value && playToken.value) {
    stopStreaming(sessionId.value, playToken.value).catch((e) => {
      logger.debug('Could not stop streaming session:', e)
    })
  }

  // Final progress update - check if player and its element still exist
  invalidateSurface()
  // videoJsPlayer may be disposed before onUnmounted is called
  if (videoJsPlayer.value && videoJsPlayer.value.el_ && duration.value > 0) {
    try {
      updateProgress(
        realPlayerTime(
          videoJsPlayer.value,
          transcodeStartPosition,
          videoDuration.value || duration.value || 0,
        ),
        videoDuration.value || duration.value,
        { eventName: 'stop' },
      )
    } catch (e) {
      // Player may be disposed, ignore errors
      logger.debug('Could not save final progress:', e.message)
    }
  }

  // Clear playback status when leaving the page
  wsStore.clearPlaybackStatus()
})
</script>

<style lang="scss" scoped>
.game-platform-select {
  min-height: calc(100dvh - 60px);
}
.game-launch-panel {
  display: grid;
  gap: 16px;
  width: min(100%, 440px);
  padding: clamp(16px, 4vw, 32px);
  background: #141414;
  border: 1px solid #ffffff20;
  border-radius: 20px;
  color: white;
}
.play-page.mini-video {
  position: fixed;
  right: 16px;
  bottom: calc(76px + env(safe-area-inset-bottom));
  width: min(390px, calc(100vw - 32px));
  aspect-ratio: 16/9;
  min-height: 0 !important;
  z-index: 1900;
  border-radius: 14px;
  overflow: hidden;
  box-shadow: 0 6px 32px #0009;
  .player-wrapper {
    height: 100%;
  }
}
.mini-controls {
  position: absolute;
  inset: auto 0 0;
  display: flex;
  justify-content: space-between;
  padding: 8px;
  background: linear-gradient(transparent, #000b);
  color: white;
}
.play-page {
  background: #0a0a0a;
  padding: 0;
  min-height: inherit;
}

.player-wrapper {
  position: relative;
  width: 100%;
  max-width: 100%;
  height: calc(100vh - 50px);
  overflow: hidden;
  background: #000;

  &:fullscreen,
  &:-webkit-full-screen {
    width: 100vw;
    height: 100vh;
  }
}

.video-container {
  width: 100%;
  height: 100%;

  :deep(.video-js) {
    width: 100% !important;
    height: 100% !important;
    padding-top: 0 !important;
  }

  :deep(.vjs-tech) {
    object-fit: contain;
  }
}
</style>
