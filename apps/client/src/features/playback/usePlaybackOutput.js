import { ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { getServerUrl } from 'src/platform/authStorage'
import { isDesktopApp, isAndroidApp } from 'src/platform/runtime'
import { logger } from 'src/shared/utils/logger'
import { getItemSubtitles, getItemSubtitleContent } from 'src/features/library/mediaService'
import { applyStreamSource, playbackMimeType } from './playbackSource'
import { getDirectFileUrl, getPlaylistUrl, releaseStreamSession } from './usePlay'

function directUrl(response, t) {
  const { direct_file_url: url, direct_play: direct, token } = response
  if (response.stream_info?.source === 'offline_file') return url
  if (url && /^http:/i.test(url.trim()) && (isDesktopApp() || isAndroidApp())) {
    throw new Error(t('auth.serverAddressInvalid'))
  }
  if (url?.startsWith('blob:') || url?.startsWith('http://') || url?.startsWith('https://'))
    return url
  if (url) return `${getServerUrl(window.location.origin)}${url}`
  return direct && token ? getDirectFileUrl(token) : ''
}

// Managed subtitles use the account credentials. Pass their contents to the
// native decoder, whose media requests carry the separate playback token.
async function nativeSubtitle(id, current) {
  try {
    const list = await getItemSubtitles(id)
    const chosen = Array.isArray(list) ? list.find((item) => item?.is_default) || list[0] : null
    if (!current() || !chosen?.id) return {}
    const text = await getItemSubtitleContent(id, chosen.id)
    if (!current() || typeof text !== 'string' || !text.trim()) return {}
    const bytes = new TextEncoder().encode(text)
    let binary = ''
    for (const byte of bytes) binary += String.fromCharCode(byte)
    return {
      subtitleDataUrl: `data:text/plain;base64,${btoa(binary)}`,
      subtitleLanguage: chosen.language || null,
    }
  } catch (error) {
    if (current()) logger.warn('Could not open managed subtitle', error)
    return {}
  }
}

export function usePlaybackOutput({
  state,
  media,
  nativePlayer,
  progress,
  readiness,
  loadPreferences,
}) {
  const { t } = useI18n()
  const {
    loading,
    status,
    errorMessage,
    sessionId,
    playToken,
    videoDuration,
    directStreamUrl,
    transcodeStartPosition,
  } = state
  const webSourceVersion = ref(0)

  function fail(message) {
    status.value = 'error'
    errorMessage.value = message || t('playPage.failedToStartPlayback')
    loading.value = false
  }

  function nativeReady() {
    status.value = 'native-streaming'
    loading.value = false
    progress.lastPosition.value = 0
  }

  async function openNative(response, url, current, startPosition, paused) {
    const id = media.uuid.value
    await nativePlayer.subscribe()
    if (!current()) return
    const subtitle = url.startsWith('file://') ? {} : await nativeSubtitle(id, current)
    if (!current()) return
    try {
      await nativePlayer.open({
        url,
        ...subtitle,
        ...(response.direct_play &&
          response.audio_track != null && {
            audioTrack: response.audio_track,
            audioLanguage: response.audio_language || undefined,
          }),
        headers: playToken.value ? { Authorization: `Bearer ${playToken.value}` } : undefined,
        startPosition,
        ...(sessionId.value && !directStreamUrl.value
          ? { streamOffset: transcodeStartPosition.value, mediaDuration: videoDuration.value }
          : {}),
        title: media.contentTitle.value,
        startPaused: !!paused,
        itemGuid: id,
        isTranscode: Boolean(sessionId.value) && !response.direct_play,
      })
      if (current()) nativeReady()
    } catch (error) {
      if (current()) fail(String(error?.message || error))
    }
  }

  function releaseCurrentSession() {
    const released = releaseStreamSession(sessionId.value, playToken.value)
    sessionId.value = ''
    playToken.value = ''
    return released
  }

  async function prepareHls(current) {
    const id = sessionId.value
    const token = playToken.value
    let ready = false
    let message
    try {
      ready = await readiness.waitForHlsStreamReady(id, token)
    } catch (error) {
      if (error?.httpStatus) message = t('playPage.sourceHttpError', { code: error.httpStatus })
      else logger.warn('Failed to check the playlist', error)
    }
    if (!current() || sessionId.value !== id || playToken.value !== token) return false
    // The readiness check has its own retry budget. Starting a fresh transcode
    // here would multiply that budget on every network recovery.
    if (!ready) {
      void releaseCurrentSession()
      fail(message)
    }
    return ready
  }

  async function open(response, { current, startPosition, paused, resume = null }) {
    if (!current()) return
    applyStreamSource(state, response, { url: directUrl(response, t) })
    videoDuration.value = response.duration || 0
    state.markers.value = response.markers || null
    state.playbackTargetOptions.value = {
      ...(response.profile_id ? { profile_id: response.profile_id } : {}),
      ...(response.device_guid ? { device_guid: response.device_guid } : {}),
    }
    if (response.stream_info?.source !== 'offline_file') await loadPreferences()
    if (!current()) return
    const src = directStreamUrl.value || getPlaylistUrl(sessionId.value, playToken.value)
    if (state.nativeSurfaceRequested.value && src && !src.startsWith('blob:')) {
      return openNative(response, src, current, startPosition, paused)
    }
    if (!directStreamUrl.value && !(await prepareHls(current))) return
    if (!current()) return
    if (resume != null) webSourceVersion.value++
    state.videoSources.value = [
      { src, type: playbackMimeType(response, media.contentInfo.value?.files) },
    ]
    status.value = 'streamable'
    loading.value = false
    progress.lastPosition.value = resume ?? startPosition
    progress.startProgressUpdates()
  }

  return { open, fail, nativeReady, webSourceVersion, releaseCurrentSession }
}
