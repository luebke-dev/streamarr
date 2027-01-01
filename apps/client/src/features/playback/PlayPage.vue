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
      v-if="
        loading ||
        ['downloading', 'error', 'no-release', 'confirm_quality', 'game-platform-select'].includes(
          status,
        )
      "
      v-bind="preparation"
      :preparing-runner="preparingRunner"
      :content-info="contentInfo"
      :content-type="contentType"
      @back="goBack"
      @retry="retryStart"
      @accept-quality="acceptQuality"
    >
      <template v-if="!loading && status === 'game-platform-select'" #default>
        <GameLaunchOptions
          v-model="selectedResolution"
          :platforms="gamePlatforms"
          @select="onSelectPlatform"
        />
      </template>
    </PlayStatusScreen>

    <!-- Book Reader -->
    <BookReader
      v-else-if="status === 'book-reading'"
      :key="bookFileUrl"
      @reading="startReading"
      :file-url="bookFileUrl"
      @back="goBack"
      :format="bookFormat"
      :file-name="bookFileName"
      :media-guid="uuid"
    />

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
      @disconnected="leavePlayback"
    />

    <!-- mpv and Media3 render behind the shared overlay. -->
    <VideoPlayerOverlay
      v-else-if="status === 'native-streaming'"
      ref="nativeView"
      v-bind="overlayProps"
      v-on="overlayActions"
      :desktop="isDesktopApp()"
      :loaded="nativePlayer.state.value.loaded"
      :position="nativePlayer.state.value.position"
      :buffered-seconds="nativePlayer.state.value.bufferedSeconds"
      :duration="nativePlayer.state.value.duration || videoDuration || 0"
      :tracks="nativeTracks"
      :notices="nativePlayer.state.value.notices"
      :retry="desktopRetry"
      :trickplay="nativeSprites"
      :qualities="nativeQualities"
      :quality="nativeQuality"
      :transcoding="nativePlayer.summary.value?.is_transcode"
      :rate="nativePlayer.state.value.rate || 1"
      :is-paused="nativePlayer.state.value.paused"
      :fullscreen="nativePlayer.fullscreen.value"
      @volume-status="nativeVolume = $event"
      @seek-to="nativePlayer.seek"
      @change-quality="changeNativeQuality"
      @skip="seekNativeMarker"
      @property="nativePlayer.setTrackProperty"
      @speed="nativePlayer.setTrackProperty('speed', $event)"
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
      <BrowserPlaybackAdapter
        ref="webControls"
        v-show="!mini"
        v-bind="overlayProps"
        v-on="overlayActions"
        :mini="mini"
        :player-state="playerControlState"
        :trickplay="trickplayManifest"
        :transcoding="playbackMethod === 'transcode'"
        @skip="skipToPosition"
        @seek="handleSeek"
        @change-audio-track="handleAudioTrackChange"
        @toggle-play="togglePlayPause"
        @toggle-mute="toggleMute"
        @volume-change="setVolume"
        @toggle-fullscreen="toggleFullscreen"
        @select-quality="handleQualityChange"
      >
        <template #window-control>
          <q-btn
            v-if="!isAndroidApp() && !isDesktopApp() && !partyStore.isInParty"
            class="minimize-video"
            flat
            round
            dense
            icon="mdi-arrow-collapse"
            :title="t('settings.miniVideo')"
            :aria-label="t('settings.miniVideo')"
            @click="emit('minimize')"
          />
        </template>
      </BrowserPlaybackAdapter>
    </div>

    <ReportProblemDialog
      v-if="showReportDialog"
      v-model="showReportDialog"
      :media-uuid="uuid"
      @submitted="goBack"
    />
    <IdentifySongDialog
      v-if="showSongDialog"
      v-model="showSongDialog"
      :song="identifiedSong"
      :error="songError"
    />
    <StreamInfoDialog
      v-if="authStore.isSuperuser && streamInfo"
      v-model="showSourceInfo"
      :stream-info="streamInfo"
    />
  </q-page>
</template>

<script setup>
import {
  computed,
  defineAsyncComponent,
  ref,
  shallowRef,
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
import { usePlaybackSession } from './usePlaybackSession'
import { useWebSocket } from 'src/shared/api/useWebSocket'
import { useFavorite } from 'src/features/library/useFavorite'
import { useOfflineSource } from './useOfflineSource'
import { usePlayerDialogs } from './usePlayerDialogs'
import { useOfflineStore } from 'src/features/downloads/offline'
import { useRemoteControlStore } from 'src/features/remote-control/remoteControl'
import { Notify } from 'quasar'
import { formatFileSize } from 'src/shared/composables/useMediaFormatters'
import { usePartyStore } from 'src/features/parties/party'
import { usePartyConnection } from 'src/features/parties/usePartyWebSocket'
import { releaseStreamSession, requestPlayback, stopStreaming } from 'src/features/playback/usePlay'
import { logger } from 'src/shared/utils/logger'
import { realPlayerTime } from 'src/features/playback/progress/playbackPosition'
import { getTmdbImageUrl } from 'src/shared/composables/useMediaFormatters'
import { usePlaybackPreparation } from 'src/features/playback/usePlaybackPreparation'
import { useViewingProgress } from 'src/features/playback/progress/useViewingProgress'
import { useNativePlayback } from 'src/features/playback/native/useNativePlayback'
import { confirmPlayback } from 'src/features/remote-control/mediaHandoff'
import {
  preloadWindow,
  useDesktopContinuity,
} from 'src/features/playback/native/useDesktopContinuity'
import { offlineItem } from 'src/features/downloads/offlineLibrary'
import { isDesktopApp, isAndroidApp } from 'src/platform/runtime'
import VideoPlayerOverlay from './controls/VideoPlayerOverlay.vue'
import { usePlaybackStatus } from 'src/features/playback/usePlaybackStatus'
import { useVideoPlayerEvents } from 'src/features/playback/useVideoPlayerEvents'
import { useReadingPresence } from 'src/features/books/useReadingPresence'
import { useBookPlayback } from 'src/features/books/useBookPlayback'
import { usePlaybackTitles } from 'src/features/playback/usePlaybackTitles'
import { useNativePlaybackExtras } from 'src/features/playback/native/useNativePlaybackExtras'
import { useNativeQuality } from 'src/features/playback/native/useNativeQuality'
import { usePlayerControls } from 'src/features/playback/controls/usePlayerControls'
import { useGameLaunch } from 'src/features/gaming/sessions/useGameLaunch'
import { useGameParty } from 'src/features/parties/useGameParty'
import { useNextDownload } from 'src/features/downloads/useNextDownload'
import { useEpisodeNavigation } from 'src/features/playback/useEpisodeNavigation'
import { usePlaylistNavigation } from 'src/features/playback/usePlaylistNavigation'
import { playbackMetadata, usePlaybackBootstrap } from 'src/features/playback/usePlaybackBootstrap'
import { useSongIdentification } from 'src/features/playback/controls/useSongIdentification'
import { useSkipMarkers } from 'src/features/playback/markers/useSkipMarkers'
import { useMediaSession } from 'src/features/playback/useMediaSession'
import { controlVideo } from 'src/features/remote-control/videoRemote'
import { usePartySync } from 'src/features/parties/usePartySync'
import 'video.js/dist/video-js.css'

const VideoPlayer = defineAsyncComponent(() =>
  import('@videojs-player/vue').then((module) => module.VideoPlayer),
)
const BrowserPlaybackAdapter = defineAsyncComponent(
  () => import('src/features/playback/controls/BrowserPlaybackAdapter.vue'),
)
const GameLaunchOptions = defineAsyncComponent(
  () => import('src/features/gaming/sessions/GameLaunchOptions.vue'),
)
const GameStreamView = defineAsyncComponent(
  () => import('src/features/gaming/streaming/GameStreamView.vue'),
)
const BookReader = defineAsyncComponent(() => import('src/features/books/BookReader.vue'))
const PlayStatusScreen = defineAsyncComponent(
  () => import('src/features/playback/PlayStatusScreen.vue'),
)
const StreamInfoDialog = defineAsyncComponent(() => import('./controls/StreamInfoDialog.vue'))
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
  back: () => (props.mini ? emit('dismiss') : leavePlayback()),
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
const videoElement = ref(null)
// Video.js keys event handlers by track-list identity. Vue proxies would
// register remote captions on a different target from the visible list.
const videoJsPlayer = shallowRef(null)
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

const playerState = ref(null)
const {
  isFavorited,
  toggling: favoriteBusy,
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

const { skipAction, skipToPosition } = useSkipMarkers({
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
const showSourceInfo = ref(false)
watch(uuid, () => {
  showReportDialog.value = false
  showSourceInfo.value = false
})

// Download status
const streamInfo = ref(null)
const playbackMethod = ref(null)
const downloadKey = ref(null)
const playingDownload = computed(() => Boolean(downloadKey.value))

const gameParty = useGameParty({ store: partyStore, auth: authStore, uuid, contentInfo, route, t })
const { controller: partyController, guest: partyGuest, localPads } = gameParty

const {
  preparingRunner,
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
  onDetached: leavePlayback,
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
    position: () =>
      status.value === 'native-streaming'
        ? nativePlayer.state.value.position
        : transcodeStartPosition.value + streamPosition.value,
    t,
  })

// Download polling (composable owns interval + ws subscription).
const playbackPreparation = usePlaybackPreparation({
  uuid,
  status,
  loading,
  errorMessage,
  isGame: () => contentType.value === 'game',
  gamePlatform: () => (contentType.value === 'game' ? selectedPlatform.value : null),
  onRequest: () => playbackNavigation.replace('/media/' + uuid.value),
  onAvailable: () => {
    if (contentType.value === 'game') return launchGameStream(selectedPlatform.value)
    // An import or a confirmation can beat the double-click guard.
    releaseStartGuard()
    return localOnly() ? checkContent() : videoPlayerStore.startPlayback()
  },
})
const {
  screen: preparation,
  acceptQuality,
  handlePlayAction,
  startDownloadPolling,
  reset: resetPreparation,
} = playbackPreparation

function retryStart() {
  releaseStartGuard()
  resetPreparation()
  return checkContent()
}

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
  streamInfo: streamInfo.value,
  totalDuration: videoDuration.value,
  transcodeStartPosition: transcodeStartPosition.value,
  streamPosition: streamPosition.value,
  bufferedAmount: bufferedAmount.value,
  isSeeking: isSeeking.value,
  isPlaying: isPlaying.value,
}))

// Keep media actions independent of the decoder. Only the player bindings above
// translate between Video.js, Media3 and mpv.
const overlayProps = computed(() => ({
  itemGuid: uuid.value,
  offline: localOnly(),
  title: contentTitle.value,
  subtitle: contentSubtitle.value,
  mediaState: {
    contentType: contentType.value,
    isFavorited: isFavorited.value,
    favoriteBusy: favoriteBusy.value,
    identifyingLoading: identifyingSong.value,
  },
  adminStreamInfo: !!(authStore.isSuperuser && streamInfo.value),
  videoBitrateLimit: streamInfo.value?.transcoding?.max_video_bitrate,
  markers: markers.value,
  skip: activeSkip.value,
  nextUp: nextUp.value,
  canParty: canUseParty.value,
  inParty: partyStore.isInParty,
  showNavigation: showPlaybackNavigation.value,
  playlist: !!playlistId.value,
  hasPrevious: hasPreviousPlaybackItem.value,
  hasNext: hasNextPlaybackItem.value,
  previousEpisode: previousPlaybackItemData.value,
  nextEpisode: nextPlaybackItemData.value,
}))
const overlayActions = {
  close: () => goBack(),
  previous: () => playPreviousPlaybackItem(),
  next: () => playNextPlaybackItem(),
  party: () => openPartyDialog(),
  'cancel-next': () => cancelNext(),
  'toggle-favorite': async () => {
    const id = uuid.value
    if (!favoriteBusy.value && !(await toggleFavorite()) && id === uuid.value)
      Notify.create({ type: 'negative', message: t('common.failedToUpdateFavorites') })
  },
  'identify-song': handleIdentifySong,
  'report-problem': () => {
    showReportDialog.value = true
  },
  'source-info': () => {
    showSourceInfo.value = true
  },
}

// Set once per playback bootstrap; stream swaps load their source directly
// via player.src() so the reactive binding must not fire a second load.
const videoSources = ref([])
// Android receives a URL negotiated by the UI. The desktop shell negotiates its own.
const nativeSurfaceRequested = ref(false)
const switchingSurface = ref(false)
const offline = useOfflineSource({
  route,
  uuid,
  contentType,
  contentInfo,
  authStore,
  offlineStore,
  nativeSurfaceRequested,
})
const { localOnly, releaseOfflineSource } = offline
const canUseParty = computed(
  () => !localOnly() && (authStore.user?.party_join !== false || partyStore.isInParty),
)
const usingNativePlayer = computed(
  () => nativeSurfaceRequested.value || status.value === 'native-streaming',
)
let playerDisposed = false
onBeforeUnmount(() => {
  playerDisposed = true
})

const { openPartyDialog, presentPlayerDialog, dialogBusy } = usePlayerDialogs({
  uuid,
  status,
  contentType,
  localOnly,
})
const nativePlayer = useNativePlayback({
  releaseSession: releaseStreamSession,
  onSeek: (seconds, paused) => session.restartStream(seconds, { paused }),
  onProgress: (position, duration) => {
    // `updateProgress` is created further down by `useViewingProgress`; the closure is
    // only called during playback, long after both are set up.
    updateProgressRef.current?.(position, duration, { isPaused: nativePlayer.state.value.paused })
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
const quality = useNativeQuality({
  currentItem: uuid,
  canRecover: () => !playingDownload.value && !localOnly() && !partyStore.isInParty,
})
const { qualityChoices, selectedQuality, recoveryHeight } = quality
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
function cancelNext() {
  cancelAdvance.value = true
  discardNext()
}
const continuity = useDesktopContinuity({
  player: nativePlayer,
  guid: uuid,
  markers,
  recoveryHeight,
  advance: () => onVideoEnded(),
  next: () =>
    !cancelAdvance.value &&
    !partyStore.isInParty &&
    contentType.value === 'episode' &&
    nextPlaybackItemData.value?.guid,
  downloaded: (id) => !!offlineItem(id),
  enabled: () =>
    isDesktopApp() &&
    status.value === 'native-streaming' &&
    !localOnly() &&
    !switchingSurface.value,
  release: releaseStreamSession,
  fail: (message) => {
    errorMessage.value = message || t('playPage.nativePlayback.interrupted')
    loading.value = false
    status.value = 'error'
    void nativePlayer.stop()
  },
})
const { retry: desktopRetry, discard: discardNext, prepare: prepareNext } = continuity

function handleBrowserEnd() {
  if (!recovery.waiting.value && !switchingSurface.value && !videoJsPlayer.value?.error?.())
    void onVideoEnded()
}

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
      switchingSurface.value ||
      state.itemGuid !== uuid.value
    )
      return
    if (state.duration > 0) videoDuration.value = state.duration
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
      !switchingSurface.value &&
      nativePlayer.state.value.itemGuid === uuid.value
    ) {
      if (localOnly()) goBack()
      else {
        void onVideoEnded()
      }
    }
  },
)

const activeSkip = computed(() => skipAction(t))
const updateProgressRef = { current: null }

// Report native state through the same device channel as the web player.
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

const webControls = ref(null)
const nativeTracks = ref(null)
// Adaptive Media3 variants are selected in the decoder. A single rendition
// can instead switch to an available server transcode.
const nativeQualities = computed(() => {
  const videos = nativeTracks.value?.video
  return videos?.length > 1 ? videos : qualityChoices.value
})
const nativeQuality = computed(() => {
  const tracks = nativeTracks.value
  return tracks?.video?.length > 1
    ? tracks.video.findIndex((v) => v.id === tracks.selectedVideo) + 1
    : selectedQuality.value
})

let trackRequest = 0
async function refreshNativeTracks() {
  const request = ++trackRequest
  const { loaded, itemGuid } = nativePlayer.state.value
  if (!loaded || itemGuid !== uuid.value) {
    nativeTracks.value = null
    return
  }
  const tracks = await nativePlayer.fetchTracks()
  if (request === trackRequest && itemGuid === uuid.value && !playerDisposed) {
    nativeTracks.value = tracks
  }
}
watch(
  [() => nativePlayer.state.value.loaded, () => nativePlayer.state.value.tracksRevision, uuid],
  refreshNativeTracks,
)

async function changeNativeQuality(index) {
  if (!Number.isInteger(index) || index < 0 || switchingSurface.value) return
  const videos = nativeTracks.value?.video
  if (!(videos?.length > 1)) return session.changeStreamQuality(index)
  if (index > videos.length) return
  await nativePlayer.setTrackProperty('vid', index === 0 ? 'auto' : videos[index - 1].id)
  return refreshNativeTracks()
}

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
  await refreshNativeTracks()
}

/** Switches mpv's subtitle track, or turns subtitles off with `null`. */
const onSelectSubtitleTrack = async (trackId) => {
  await nativePlayer.selectSubtitleTrack(trackId)
  await refreshNativeTracks()
}

// Poll for download status (handled by useDownloadPolling composable above)

const { setupMediaSession } = useMediaSession({
  contentInfo,
  contentType,
  videoJsPlayer,
  playNextEpisode: playNextPlaybackItem,
  playPreviousEpisode: playPreviousPlaybackItem,
  getTmdbImageUrl,
})

async function applyRemoteTracks({ audio_track: audio, subtitle_track: subs }) {
  if (nativePlayer.state.value.active) {
    if (Number.isInteger(audio)) await onSelectAudioTrack(audio)
    if (Number.isInteger(subs)) await onSelectSubtitleTrack(subs < 0 ? null : subs)
  } else {
    if (Number.isInteger(audio)) webControls.value?.selectAudioTrack(audio)
    if (Number.isInteger(subs)) webControls.value?.selectSubtitle(subs)
  }
}

function controlRemoteVideo(command, payload, target) {
  if (localOnly() || ['game', 'book', 'music'].includes(contentType.value)) return
  const expected = payload.expected_media_guid
  if (
    expected &&
    (expected !== uuid.value || expected !== wsStore.currentPlayback.value?.mediaGuid)
  )
    return
  return controlVideo(
    {
      native: nativePlayer.state.value.active ? nativePlayer : null,
      web: videoJsPlayer.value,
      router: playbackNavigation,
      onTrackOptions: applyRemoteTracks,
      onNativeVolume: (value) => nativeView.value?.reflectVolume(value),
      onSeek: (position) => videoPlayerStore.seek(position),
      next: playNextPlaybackItem,
      previous: playPreviousPlaybackItem,
      offset: transcodeStartPosition.value,
      duration: videoDuration.value || duration.value,
    },
    command,
    payload,
    target,
  )
}

// Media3 reports absolute episode time, including the server seek offset.
const nativePartyPlayer = {
  currentTime: () => nativePlayer.state.value.position,
  paused: () => nativePlayer.state.value.paused,
  play: () => nativePlayer.setPaused(false),
  pause: () => nativePlayer.setPaused(true),
  playbackRate: (rate) => {
    if (rate == null) return nativePlayer.state.value.rate || 1
    return nativePlayer.setTrackProperty('speed', rate)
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
  if (!usingNativePlayer.value || !state.loaded || switchingSurface.value || !partyStore.isInParty)
    return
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
  streamInfo,
  playbackMethod,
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

// The native callback is registered before the shared progress tracker.
updateProgressRef.current = updateProgress

const session = usePlaybackSession({
  media: { uuid, route, contentType, contentInfo, contentTitle },
  state: {
    ...playbackRefs,
    loading,
    streamInfo,
    playbackMethod,
    markers,
    playbackPrefs,
    videoSources,
    downloadKey,
    playingDownload,
    nativeSurfaceRequested,
    usingNativePlayer,
    switchingSurface,
    videoJsPlayer,
  },
  authStore,
  nativePlayer,
  quality,
  continuity,
  preparation: playbackPreparation,
  offline,
  progress,
  openBookFile,
  onBack: () => goBack(),
  onOfflineEpisode: () => {
    if (!nextEpisodeData.value) void checkEpisodeNavigation()
  },
})
const {
  startPlayback,
  restartNativePlayback,
  releaseStartGuard,
  loadSavedTrackPreferences,
  invalidateSurface,
  webSourceVersion,
  recovery,
  retryTransport,
  isPositionBuffered,
  swapStreamSource,
} = session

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
  startDownloadPolling,
  t,
})

// Stream-source swap helpers (Tier-3 seek, audio-track switch, quality switch)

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

const { nativeSprites, nextUp } = useNativePlaybackExtras({
  trickplayManifest,
  previewSession,
  cancelAdvance,
  nextEpisode: computed(() => (hasNextPlaybackItem.value ? nextPlaybackItemData.value : null)),
  contentType,
})

// Navigation
async function disconnectNativeGame() {
  await stopNativeGameStream({ release: false })
  status.value = 'idle'
  leavePlayback()
}

function leavePlayback() {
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
const startReading = useReadingPresence({ wsStore, status, uuid, contentInfo, goBack, localOnly })

// Trust the actual decoder over the last WebSocket heartbeat. A delayed
// command must never replace a different episode, group or game.
function currentVideo(id) {
  if (
    !id ||
    id !== uuid.value ||
    playerDisposed ||
    dialogBusy() ||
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
onBeforeUnmount(
  remoteControlStore.registerPlayer({
    switchGame: switchVideoToGame,
    control: controlRemoteVideo,
  }),
)

async function onSelectPlatform(option) {
  if (loading.value) return
  if (option.downloaded) {
    if (!option.can_launch) return
    await launchGameStream(option.platform)
    if (status.value === 'downloading') startDownloadPolling()
    return
  }
  if (!option.release_available) return

  const id = uuid.value
  loading.value = true
  try {
    const response = await requestPlayback(id, { game_platform: option.platform })
    if (uuid.value !== id || status.value !== 'game-platform-select') return
    if (response.status !== 'downloading') {
      Notify.create({ type: 'warning', message: t('playPage.gameDownloadFailed') })
      return playbackNavigation.replace('/media/' + id)
    }
    if (!option.can_launch) {
      Notify.create({ type: 'positive', message: t('playPage.downloadStarted') })
      return playbackNavigation.replace('/media/' + id)
    }
    selectedPlatform.value = option.platform
    handlePlayAction(response)
  } catch {
    if (uuid.value === id)
      Notify.create({ type: 'negative', message: t('playPage.gameDownloadFailed') })
  } finally {
    if (uuid.value === id) loading.value = false
  }
}

// Reset state for new content
const resetState = () => {
  loading.value = true
  // Reset session/positions/status held in the video-player store
  videoPlayerStore.reset()
  contentInfo.value = null
  lastPosition.value = 0
  resetPreparation()
  releaseOfflineSource()
  videoSources.value = []
  videoJsPlayer.value = null
  playerState.value = null
  videoElement.value = null
  invalidateSurface()
  resetEpisodeNavigation()
  resetPlaylistNavigation()

  // Clear any existing intervals
  stopProgressUpdates()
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
  if (!playerDisposed) await session.startOffline()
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

  // Regular progress updates
  startProgressUpdates()
})

// === Custom Player Controls Handlers ===

// Stream-source swap helpers (isPositionBuffered, abortPendingHlsRequests,
// swapStreamSource) come from useStreamSwap composable above.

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
  streamInfo,
  directStreamUrl,
  sessionId,
  playToken,
  swapStreamSource,
  isPositionBuffered,
})

const unregisterPlayer = videoPlayerStore.registerPlayer({
  startPlayback,
  seek: (seconds) => (usingNativePlayer.value ? nativePlayer.seek(seconds) : handleSeek(seconds)),
})

onBeforeUnmount(() => {
  // Stop download polling — the composable's WS subscription would otherwise
  // survive unmount and resume playback against a torn-down page.
  resetPreparation()

  // Remove beforeunload listener
  window.removeEventListener('beforeunload', saveProgressOnUnload)

  // Exit fullscreen if still active
  if (document.fullscreenElement) {
    const exit = document.exitFullscreen || document.webkitExitFullscreen
    if (exit) exit.call(document)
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

  unregisterPlayer()
  wsStore.clearPlaybackStatus()
})
</script>

<style lang="scss" scoped>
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

.play-page:not(.mini-video) .player-wrapper {
  position: fixed;
  inset: 0;
  z-index: 2001;
}

.player-wrapper {
  position: relative;
  width: 100%;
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
