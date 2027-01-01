import { onBeforeUnmount, shallowRef, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { useTimeoutRegistry } from 'src/shared/composables/useTimeoutRegistry'
import { registerDeviceCapabilities } from 'src/shared/devices/registerDevice'
import { logger } from 'src/shared/utils/logger'
import { getNativePlayer } from 'src/platform/nativePlayer'
import { localContentUrl } from 'src/platform/nativeOffline'
import { isDesktopApp, isAndroidApp } from 'src/platform/runtime'
import { getMediaUserData } from 'src/features/library/mediaService'
import { describeDownload, offlineItem } from 'src/features/downloads/offlineLibrary'
import { getPositionHistory, getPlaybackResume } from './progress/historyApi'
import { usesNativePlayback } from './native/useNativePlayback'
import { startPlayback as requestPlayback, releaseStreamSession } from './usePlay'
import { playbackRequest, restartRequest, startNumber } from './playbackRequest'
import { usePlaybackOutput } from './usePlaybackOutput'
import { usePlaybackRetry, transportFailure } from './usePlaybackRetry'
import { useStreamReadiness } from './useStreamReadiness'
import { useStreamSwap } from './useStreamSwap'

// A route owns one playback attempt, including its offline selection, native
// handoff and retries. Every delayed continuation must still own that route.
export function usePlaybackSession({
  media,
  state,
  authStore,
  nativePlayer,
  quality,
  continuity,
  preparation,
  offline,
  progress,
  openBookFile,
  onBack,
  onOfflineEpisode,
}) {
  const { t } = useI18n()
  const { uuid, route, contentType, contentInfo } = media
  const {
    loading,
    status,
    nativeSurfaceRequested,
    playingDownload,
    downloadKey,
    switchingSurface,
    trackPreferences,
  } = state
  const { localOnly, tryOfflinePlayback, prefersOfflinePlayback } = offline
  const { showQualityWarning, confirmedQuality, handlePlayAction } = preparation
  const timers = useTimeoutRegistry()
  const recovery = usePlaybackRetry(uuid)
  const readiness = useStreamReadiness()
  const output = usePlaybackOutput({
    state,
    media,
    nativePlayer,
    progress,
    readiness,
    loadPreferences,
  })
  const swap = useStreamSwap({ state, uuid, readiness, onSwapError: () => output.fail() })

  let generation = 0
  let disposed = false
  let starting = false
  let guard
  let requestedPosition = 0
  let bypassDownload = false
  let localOpening = false
  let fallbackTried = false
  let trackRequest
  const negotiatedOptions = shallowRef(null)

  function capture() {
    const run = generation
    const id = uuid.value
    return () => !disposed && run === generation && id === uuid.value
  }

  function releaseStartGuard() {
    timers.clear(guard)
    starting = false
  }

  function invalidateSurface() {
    generation++
    releaseStartGuard()
    recovery.cancel()
    swap.cancelStreamSwap()
    quality.resetQuality()
    switchingSurface.value = false
    downloadKey.value = null
    requestedPosition = 0
    bypassDownload = localOpening = fallbackTried = false
    negotiatedOptions.value = trackRequest = null
  }

  onBeforeUnmount(() => {
    disposed = true
    releaseStartGuard()
  })

  async function loadPreferences() {
    if (state.playbackPrefs.value) return
    try {
      state.playbackPrefs.value = await authStore.fetchPlaybackPreferences()
    } catch (error) {
      logger.warn('Failed to load playback preferences, using defaults', error)
      state.playbackPrefs.value = {
        skip_intro_mode: 'button',
        skip_outro_mode: 'button',
        skip_credits_mode: 'button',
      }
    }
  }

  function loadSavedTrackPreferences() {
    if (trackPreferences.value || !uuid.value) return
    const current = capture()
    trackRequest ??= getMediaUserData(uuid.value).then(
      (preferences) => {
        if (current()) trackPreferences.value = preferences || {}
      },
      (error) => {
        logger.debug('Failed to load saved track preferences:', error)
        if (current()) trackPreferences.value = {}
      },
    )
    return trackRequest
  }

  function failStart(error) {
    const detail = error?.response?.data?.detail
    if (error?.response?.status === 503) return output.fail(t('playPage.capacityReached'))
    if (
      typeof detail === 'string' &&
      (detail.includes('No releases') || detail.includes('No file'))
    ) {
      status.value = 'no-release'
      loading.value = false
      return
    }
    output.fail(typeof detail === 'string' ? detail : null)
  }

  async function openDownload(response, current) {
    const id = uuid.value
    if (response.book) {
      const url = await localContentUrl(response.offlineKey, response.direct_file_url).catch(
        () => null,
      )
      if (!url) return false
      if (!current() || offlineItem(id)?.key !== response.offlineKey) {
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
        await nativePlayer.start(id, requestedPosition, { offlineKey: response.offlineKey })
        if (!current()) return false
        status.value = 'native-streaming'
        loading.value = false
        if (!localOnly()) {
          void loadPreferences()
          progress.startProgressUpdates()
        }
      } else {
        await output.open(response, { current, startPosition: requestedPosition })
      }
      if (!current()) return false
      if (isAndroidApp() && !localOnly() && contentType.value === 'episode') onOfflineEpisode()
      if (nativePlayer.state.value.error || status.value === 'error')
        throw Error('Local playback failed')
      return true
    } catch {
      if (current()) {
        downloadKey.value = null
        await nativePlayer.stop()
      }
      return false
    } finally {
      if (current()) localOpening = false
    }
  }

  async function startOffline() {
    nativeSurfaceRequested.value = isAndroidApp()
    const item = offlineItem(uuid.value)
    const current = capture()
    if (item) {
      const valid = () => current() && offlineItem(item.guid)?.key === item.key
      const info = await describeDownload(item)
      if (!valid()) return
      const start = startNumber(route.query.t)
      const resume =
        start === null && item.type !== 'book'
          ? await getPlaybackResume(item.guid, item.type, { localOnly: true })
          : null
      if (!valid()) return
      contentInfo.value = info
      requestedPosition = Math.max(0, start ?? resume?.progress_seconds ?? 0)
      const response = await tryOfflinePlayback().catch(() => null)
      if (!valid() || showQualityWarning(response?.quality_warning)) return
      if (response && (await openDownload(response, current))) return
    }
    if (current()) output.fail(t('mediaDetail.emptyDownloads'))
  }

  // The desktop shell negotiates its own session. An explicit offset overrides
  // its progress lookup. Passing null lets it resume its saved position.
  async function startNativePlayback(
    override,
    current = capture(),
    mediaSourceId = route.query.media_source_id || '',
    audioTrack,
  ) {
    try {
      nativePlayer.state.value = { ...nativePlayer.state.value, error: null }
      void quality.loadServerQualities()
      void loadPreferences()
      const id = uuid.value
      await continuity.ready(id)
      if (!current()) return
      const result = await nativePlayer.start(id, override ?? null, {
        confirmedQuality: confirmedQuality.value,
        mediaSourceId,
        ...(audioTrack != null && { audioTrack }),
      })
      if (!current()) return
      if (result?.play_action) return await handlePlayAction(result.play_action)
      state.streamInfo.value = result?.stream_info || null
      state.playbackMethod.value = result?.playback_method || null
      output.nativeReady()
      progress.startProgressUpdates()
    } catch (error) {
      if (current()) output.fail(String(error?.message || error))
    }
  }

  async function requestSession(id, options, current) {
    const response = await requestPlayback(id, options)
    if (current()) return response
    await releaseStreamSession(response.session_id, response.token)
    return null
  }

  async function playResponse(response, current, override, mediaSourceId) {
    if (response.book_tracks?.length && response.audio_only) {
      const id = uuid.value
      const [{ useAudioPlayerStore }, history] = await Promise.all([
        import('src/features/music/audioPlayer'),
        getPositionHistory(id, 'book').catch(() => null),
      ])
      if (!current()) return
      void useAudioPlayerStore().playBook(id, response, history, override, mediaSourceId)
      onBack()
      return
    }
    if (response.book_only && response.token) return openBookFile(response)
    if (
      response.status === 'ready' ||
      ['streamable', 'available'].includes(response.availability)
    ) {
      return output.open(response, { current, startPosition: requestedPosition })
    }
    return handlePlayAction(response)
  }

  async function startPlayback(recoveryPosition = null) {
    if (starting || disposed) return
    starting = true
    const current = capture()
    try {
      registerDeviceCapabilities()
      await loadSavedTrackPreferences()
      if (!current()) return
      const { options, override } = playbackRequest(route.query, {
        recoveryPosition,
        lastPosition: progress.lastPosition.value,
        confirmedQuality: confirmedQuality.value,
        savedAudio: trackPreferences.value?.selected_audio_track_index,
      })
      // A direct play can echo a start_position of zero even when resuming.
      requestedPosition = Number(options.start_position) || 0
      if (options.audio_track != null) state.currentAudioStreamIndex.value = options.audio_track
      const mediaSourceId = options.media_source_id || ''
      const native = getNativePlayer()
      const wantsNative = usesNativePlayback({
        isDesktop: isDesktopApp(),
        isAndroid: isAndroidApp(),
        contentType: contentType.value,
      })
      nativeSurfaceRequested.value = wantsNative && native?.negotiation === 'ui'
      if (
        !bypassDownload &&
        (wantsNative || contentType.value === 'book' || prefersOfflinePlayback())
      ) {
        const response = await tryOfflinePlayback(mediaSourceId).catch(() => null)
        if (!current() || showQualityWarning(response?.quality_warning)) return
        if (response?.offlineKey) {
          if ((await openDownload(response, current)) || !current() || localOnly()) return
          bypassDownload = true
        } else if (response && contentType.value !== 'book') {
          await output.open(response, { current, startPosition: requestedPosition })
          return
        }
      }
      if (wantsNative && native?.negotiation === 'shell') {
        await startNativePlayback(override, current, mediaSourceId, options.audio_track)
        return
      }
      if (nativeSurfaceRequested.value) {
        options.direct_file_seek = true
        options.direct_audio_tracks = true
        void quality.loadServerQualities()
        fallbackTried = false
      }
      negotiatedOptions.value = options
      const response = await requestSession(uuid.value, options, current)
      if (response && current()) await playResponse(response, current, override, mediaSourceId)
    } catch (error) {
      if (current()) failStart(error)
    } finally {
      if (current()) {
        timers.clear(guard)
        guard = timers.schedule(releaseStartGuard, 1000)
      }
    }
  }

  function retryTransport(error, seconds, paused) {
    if (
      !negotiatedOptions.value ||
      localOnly() ||
      playingDownload.value ||
      !transportFailure(error)
    )
      return false
    return recovery.schedule(() => restartStream(seconds, { paused, recovering: true }))
  }

  async function restartStream(
    seconds,
    { fallback = false, change, paused = false, recovering = false } = {},
  ) {
    if (!negotiatedOptions.value || switchingSurface.value || disposed) return
    if (!recovering) recovery.cancel()
    const current = capture()
    const options = restartRequest(negotiatedOptions.value, seconds, {
      source: state.currentMediaSourceId.value,
      native: nativeSurfaceRequested.value,
      paused: change?.paused ?? paused,
      height: change?.height,
      fallback,
    })
    if (fallback) fallbackTried = true
    switchingSurface.value = true
    try {
      requestedPosition = seconds
      if (state.sessionId.value) await output.releaseCurrentSession()
      if (!current()) return
      const response = await requestSession(uuid.value, options, current)
      if (!current() || !response) return
      if (!response.session_id && !response.direct_file_url && !response.direct_play)
        throw new Error(t('playPage.failedToStartPlayback'))
      negotiatedOptions.value = options
      if (change?.index != null) quality.selectQuality(change.index)
      await output.open(response, {
        current,
        startPosition: seconds,
        paused: options.startPaused,
        resume: nativeSurfaceRequested.value ? null : seconds,
      })
    } catch (error) {
      if (!current() || (recovering && retryTransport(error, seconds, paused))) return
      if (nativeSurfaceRequested.value) await nativePlayer.stop()
      if (current()) failStart(error)
    } finally {
      if (current()) switchingSurface.value = false
    }
  }

  async function changeStreamQuality(index) {
    const { position, paused } = nativePlayer.state.value
    const height = quality.qualityChoices.value[index - 1]?.height || null
    if (localOnly() || (index && !height)) return
    if (nativeSurfaceRequested.value)
      return restartStream(position, { change: { index, height, paused } })
    const current = capture()
    switchingSurface.value = true
    try {
      const changed = await nativePlayer.restartAt(position, height)
      if (changed !== false && current()) quality.selectQuality(index)
    } catch (error) {
      if (current()) failStart(error)
    } finally {
      if (current()) switchingSurface.value = false
    }
  }

  function restartNativePlayback() {
    if (playingDownload.value) return nativePlayer.seek(0)
    if (!nativeSurfaceRequested.value) return nativePlayer.restartAt(0)
    return negotiatedOptions.value ? restartStream(0) : nativePlayer.seek(0)
  }

  watch(
    () => nativePlayer.state.value.error,
    async (error) => {
      if (!error || localOpening || !state.usingNativePlayer.value) return
      const { errorCode, httpStatus, position, paused, itemGuid } = nativePlayer.state.value
      if (itemGuid && itemGuid !== uuid.value) return
      if (
        playingDownload.value &&
        !localOnly() &&
        !authStore.serverUnavailable &&
        !bypassDownload
      ) {
        const current = capture()
        bypassDownload = true
        downloadKey.value = null
        await nativePlayer.stop()
        if (current()) {
          releaseStartGuard()
          void startPlayback(position || requestedPosition)
        }
        return
      }
      if (isDesktopApp()) {
        if (!continuity.recover()) output.fail(error)
        return
      }
      if (localOnly()) void nativePlayer.stop()
      if (!switchingSurface.value) {
        const resume = position ?? requestedPosition
        if (
          errorCode === 2002 &&
          negotiatedOptions.value &&
          navigator.onLine !== false &&
          !httpStatus
        ) {
          const height = quality.recoveryHeight()
          if (height) return restartStream(resume, { change: { height, paused } })
        }
        if (retryTransport({ errorCode, httpStatus }, resume, paused)) return
        if (negotiatedOptions.value && !fallbackTried && errorCode >= 4001 && errorCode <= 4005)
          return restartStream(position || requestedPosition, { fallback: true })
      }
      output.fail(httpStatus ? t('playPage.sourceHttpError', { code: httpStatus }) : error)
    },
  )

  return {
    ...swap,
    webSourceVersion: output.webSourceVersion,
    recovery,
    loadSavedTrackPreferences,
    startPlayback,
    startOffline,
    startNativePlayback,
    restartNativePlayback,
    negotiatedOptions,
    releaseStartGuard,
    restartStream,
    retryTransport,
    invalidateSurface,
    changeStreamQuality,
  }
}
