import { describeAudio } from 'src/features/playback/progress/playbackSample'
import { isDesktopApp, isAndroidApp } from 'src/platform/runtime'
import { transportFailure } from 'src/features/playback/usePlaybackRetry'
import { getMediaAvailability } from 'src/features/library/mediaService'
import {
  requestPlayback as requestMedia,
  getAudioFileUrl,
  getPlaylistUrl,
} from 'src/features/playback/usePlay'
import { readDownloadPhase, readDownloadProgress } from 'src/features/downloads/downloadPhase'
import { logger } from 'src/shared/utils/logger'
import { playerTrack } from './musicTracks'

export async function resolveAudioUrl(player, track, loadId, prefetch) {
  const localOnly = prefetch || track.localOnly
  const mediaGuid = track.bookGuid || track.guid
  const sourceId = track.bookGuid && track.guid
  if (!track.bookGuid && (isDesktopApp() || isAndroidApp())) {
    const { localSongSource } = await import('./localSongSource')
    const url = await localSongSource(track.guid).catch(() => null)
    if (url && loadId === player._loadId) describeAudio(track, null)
    if (url || loadId !== player._loadId || track.deviceOnly) return url
  }
  if (track.needsTitle) {
    const { getMediaItem } = await import('src/features/library/mediaApi')
    const item = await getMediaItem(track.guid, {
      load_files: false,
      load_releases: false,
      load_external_ids: false,
    })
    if (loadId !== player._loadId || item?.media_type !== 'SONGS') return null
    Object.assign(track, playerTrack({ ...item, guid: track.guid }), { needsTitle: false })
  }
  const maxAttempts = 120 // ~10 min at 5s intervals
  const pollInterval = 5000

  const requestPlayback = () =>
    requestMedia(mediaGuid, {
      ...(sourceId && { media_source_id: sourceId }),
      ...(localOnly && { local_only: true }),
      supported_audio_codecs: 'aac,mp3,opus,flac,vorbis',
    })

  try {
    let playback = await requestPlayback()
    if (loadId !== player._loadId) return null
    if (localOnly && playback.status && playback.status !== 'ready') return null
    // Search and acquisition have independent permissions and rate limits.
    // Confirm this one user-initiated play once its release search has finished.
    let awaitingRelease = playback.status === 'searching'

    for (let attempt = 0; playback.status && playback.status !== 'ready'; attempt++) {
      if (attempt >= maxAttempts || loadId !== player._loadId) return null
      const phase = readDownloadPhase(playback)
      if (playback.status === 'request') {
        player.error = 'request'
        return null
      }
      if (
        ['unavailable', 'failed', 'error'].includes(playback.status) ||
        ['failed', 'error', 'cancelled', 'canceled', 'probe_failed'].includes(phase)
      ) {
        player.error = 'unavailable'
        return null
      }
      if (phase === 'paused') {
        // Only a new user action may resume waiting after a deliberate pause.
        player.error = 'paused'
        return null
      }
      player.statusMessage = phase || 'preparing'
      player.downloadProgress = readDownloadProgress(playback.download_progress)
      await new Promise((resolve) => setTimeout(resolve, pollInterval))
      if (loadId !== player._loadId) return null

      let state
      try {
        state = await getMediaAvailability(mediaGuid)
      } catch (error) {
        if (transportFailure(error)) continue
        throw error
      }
      if (loadId !== player._loadId) return null
      const readyToAcquire =
        awaitingRelease &&
        (state?.status === 'downloadable' ||
          (state?.status === 'downloading' && readDownloadPhase(state) === 'preparing'))
      if (readyToAcquire || state?.status === 'available') {
        awaitingRelease = false
        playback = await requestPlayback()
        if (loadId !== player._loadId) return null
      } else {
        playback = state || playback
      }
    }

    if (loadId !== player._loadId) return null

    if (!prefetch) {
      player.error = null
      player.statusMessage = null
    }
    if (playback.replay_gain) track.replayGain = playback.replay_gain
    const { token, audio_only, session_id } = playback

    if (token && (audio_only || session_id)) describeAudio(track, playback)
    if (audio_only && token) {
      return getAudioFileUrl(token)
    }

    if (session_id && token) {
      return getPlaylistUrl(session_id, token)
    }
  } catch (err) {
    if (!prefetch) logger.warn('Could not get audio stream:', err.message)
  }
  return null
}
