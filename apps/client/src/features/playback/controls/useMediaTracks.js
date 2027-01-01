import { browserQuality } from './browserQuality'
import { getMediaStreams } from 'src/features/playback/usePlay'
import { ref, computed, watch } from 'vue'
import { storeToRefs } from 'pinia'
import { api } from 'src/shared/api/client'
import { logger } from 'src/shared/utils/logger'
import { useTimeoutRegistry } from 'src/shared/composables/useTimeoutRegistry'
import { useVideoPlayerStore } from 'src/features/playback/videoPlayer'

const TRACKS_RETRY_DELAY_MS = 2000

// PlayPage has already loaded the user's track preferences before negotiation.
// The controls only fetch the streams for the file actually selected.
export function useMediaTracks({
  getContentId,
  getContentType,
  getPlayer,
  getStreamInfo,
  onChangeAudioTrack,
  onSelectQuality,
}) {
  // Track lists live in the video-player store (single source of truth for the
  // player state); the selected audio track is derived from the store's
  // currentAudioStreamIndex rather than kept as a second copy here.
  const videoPlayerStore = useVideoPlayerStore()
  const { audioTracks, subtitleTracks, qualityLevels: options } = storeToRefs(videoPlayerStore)
  const currentSubtitle = ref(null)
  const streamInfo = computed(getStreamInfo)
  const quality = computed(() =>
    browserQuality(options.value, streamInfo.value, videoPlayerStore.currentMediaSourceId),
  )
  const qualityLevels = computed(() => quality.value.levels)
  const currentQuality = computed(() => quality.value.index)
  const currentAudioTrack = computed(() => {
    const tracks = audioTracks.value
    if (!tracks.length) return null
    const streamIndex = videoPlayerStore.currentAudioStreamIndex
    if (streamIndex == null) return 0
    const idx = tracks.findIndex((track) => track.streamIndex === streamIndex)
    return idx >= 0 ? idx : 0
  })
  const remoteSubtitleTracks = new Map()
  const trackTimers = useTimeoutRegistry()
  let captionRequest
  let pendingSubtitle

  const subtitleLabel = (stream, fallback) => {
    const flags = []
    if (stream.forced) flags.push('Forced')
    if (stream.default) flags.push('Default')
    const suffix = flags.length ? ` (${flags.join(', ')})` : ''
    return stream.title || stream.language || `${fallback}${suffix}`
  }

  const srtToVtt = (content) => {
    if (!content) return 'WEBVTT\n\n'
    if (content.trimStart().startsWith('WEBVTT')) return content
    return `WEBVTT\n\n${content.replace(/\r/g, '').replace(/(\d\d:\d\d:\d\d),(\d{3})/g, '$1.$2')}`
  }

  const persistTrackPreferences = async (payload) => {
    const contentId = getContentId()
    if (!contentId) return
    videoPlayerStore.trackPreferences = { ...videoPlayerStore.trackPreferences, ...payload }
    try {
      await api.put(`/api/media/${contentId}/user-data`, payload)
    } catch (error) {
      logger.debug('[useMediaTracks] Failed to persist track preference:', error)
    }
  }

  function resetSubtitles() {
    captionRequest?.abort()
    captionRequest = pendingSubtitle = null
    for (const value of remoteSubtitleTracks.values()) {
      if (value.blobUrl) {
        URL.revokeObjectURL(value.blobUrl)
      }
    }
    remoteSubtitleTracks.clear()
  }

  const preferredIndex = (items, preferences, kind) => {
    if (!preferences) return null
    if (kind === 'audio') {
      if (preferences.selected_audio_track_index != null) {
        return items.findIndex(
          (item) => item.streamIndex === preferences.selected_audio_track_index,
        )
      }
      if (preferences.selected_audio_language) {
        return items.findIndex((item) => item.language === preferences.selected_audio_language)
      }
      return null
    }
    if (preferences.selected_subtitle_track_id) {
      return items.findIndex((item) => item.id === preferences.selected_subtitle_track_id)
    }
    if (preferences.selected_subtitle_track_index != null) {
      return items.findIndex(
        (item) => item.streamIndex === preferences.selected_subtitle_track_index,
      )
    }
    if (preferences.selected_subtitle_language) {
      return items.findIndex((item) => item.language === preferences.selected_subtitle_language)
    }
    return null
  }

  function applyTracks(data) {
    const preferences = videoPlayerStore.trackPreferences
    audioTracks.value = (data.audio_streams || []).map((stream, index) => ({
      label: stream.title || stream.language || `Audio ${index + 1}`,
      language: stream.language,
      index: stream.index !== undefined ? stream.index : index,
      streamIndex: stream.stream_index !== undefined ? stream.stream_index : index,
      channels: stream.channels,
      codec: stream.codec_name,
    }))
    if (videoPlayerStore.currentAudioStreamIndex == null) {
      const index = preferredIndex(audioTracks.value, preferences, 'audio')
      const chosen = audioTracks.value[index] ?? audioTracks.value[0]
      videoPlayerStore.currentAudioStreamIndex = chosen?.streamIndex ?? null
    }
    subtitleTracks.value = (data.subtitle_streams || []).map((stream, index) => ({
      label: subtitleLabel(stream, `Subtitle ${index + 1}`),
      language: stream.language,
      id: stream.id,
      index: stream.index !== undefined ? stream.index : index,
      streamIndex: stream.stream_index,
      codec: stream.codec_name,
      format: stream.format || stream.codec_name,
      forced: stream.forced,
      default: stream.default,
      source: stream.source || 'embedded',
      url: stream.url,
      contentUrl: stream.content_url,
    }))
    options.value = data.quality_options || []
    const selected = preferredIndex(subtitleTracks.value, preferences, 'subtitle')
    const index =
      selected != null && selected >= 0
        ? selected
        : subtitleTracks.value.findIndex((track) => track.default)
    if (index >= 0) selectSubtitle(index, { persist: false })
  }

  async function loadTracks(contentId, sourceId, signal) {
    // Retry an empty response once, after it has arrived. A slow response
    // must not start more requests while the first one is in flight.
    for (let attempt = 0; attempt < 2; attempt++) {
      if (attempt && !(await trackTimers.delay(TRACKS_RETRY_DELAY_MS))) return
      if (signal.aborted) return
      try {
        const data = await getMediaStreams(contentId, sourceId, signal)
        if (signal.aborted) return
        applyTracks(data)
        if (audioTracks.value.length || subtitleTracks.value.length) return
      } catch (error) {
        if (signal.aborted) return
        logger.debug('Could not load media tracks', error)
        if ([401, 403].includes(error.response?.status)) return
      }
    }
  }

  const disableTextTracks = (player) => {
    const textTracks = player?.textTracks?.()
    if (!textTracks) return
    for (let i = 0; i < textTracks.length; i++) {
      const track = textTracks[i]
      if (track.kind === 'subtitles' || track.kind === 'captions') track.mode = 'disabled'
    }
  }

  const loadManagedSubtitleTrack = async (player, subtitle, signal) => {
    const cacheKey = subtitle.id || subtitle.url || subtitle.contentUrl
    const cached = remoteSubtitleTracks.get(cacheKey)
    if (cached?.track) return cached.track

    let blobUrl = cached?.blobUrl
    if (!blobUrl && subtitle.contentUrl) {
      const response = await api.get(subtitle.contentUrl, { responseType: 'text', signal })
      if (signal.aborted || player !== getPlayer()) return null
      const format = (subtitle.format || subtitle.codec || '').toLowerCase()
      const text = format === 'vtt' || format === 'webvtt' ? response.data : srtToVtt(response.data)
      blobUrl = URL.createObjectURL(new Blob([text], { type: 'text/vtt' }))
    }
    const src = blobUrl || subtitle.url
    if (!src) return null
    // A fast local request may finish before the source is attached. Video.js
    // drops tracks created before loadstart. Keep the converted file for later.
    if (player.readyState?.() === 0) {
      remoteSubtitleTracks.set(cacheKey, { blobUrl })
      return null
    }

    const remote = player.addRemoteTextTrack(
      {
        kind: 'subtitles',
        label: subtitle.label,
        srclang: subtitle.language || 'und',
        src,
        default: false,
      },
      false,
    )
    const track = remote?.track || remote
    remoteSubtitleTracks.set(cacheKey, { track, blobUrl })
    return track
  }

  function embeddedTrack(player, subtitle) {
    const tracks = Array.from(player.textTracks() || []).filter(
      (track) => track.kind === 'subtitles' || track.kind === 'captions',
    )
    return (
      tracks.find((track) => subtitle.label && track.label === subtitle.label) ||
      tracks.find((track) => subtitle.language && track.language === subtitle.language) ||
      tracks[subtitle.index]
    )
  }

  async function selectSubtitle(index, { persist = true } = {}) {
    captionRequest?.abort()
    pendingSubtitle = null
    const player = getPlayer()
    if (!player) {
      currentSubtitle.value = index
      return
    }
    const subtitle = index == null ? null : subtitleTracks.value[index]
    const managed =
      subtitle && (subtitle.source !== 'embedded' || subtitle.contentUrl || subtitle.url)
    const request = new AbortController()
    captionRequest = request
    try {
      disableTextTracks(player)
      if (subtitle) {
        const track = managed
          ? await loadManagedSubtitleTrack(player, subtitle, request.signal)
          : embeddedTrack(player, subtitle)
        if (request.signal.aborted || player !== getPlayer()) return
        if (!track) {
          pendingSubtitle = { index, persist }
          return
        }
        track.mode = 'showing'
      }
      currentSubtitle.value = subtitle ? index : null
      captionRequest = null
      if (persist)
        await persistTrackPreferences({
          selected_subtitle_track_index: managed
            ? null
            : (subtitle?.streamIndex ?? subtitle?.index ?? null),
          selected_subtitle_track_id: subtitle?.id || null,
          selected_subtitle_language: subtitle?.language || null,
        })
    } catch (error) {
      if (!request.signal.aborted) logger.error('Error selecting subtitle:', error)
    } finally {
      if (captionRequest === request) captionRequest = null
    }
  }

  // Select audio track
  const selectAudioTrack = (index) => {
    if (index === currentAudioTrack.value) {
      logger.debug('[AudioTrack] Already selected track', index)
      return
    }

    const track = audioTracks.value[index]
    if (!track) {
      logger.warn('[AudioTrack] No track at index', index)
      return
    }

    // stream_index is the 0-based position among audio streams (for ffmpeg -map 0:a:N)
    const streamIndex = track.streamIndex !== undefined ? track.streamIndex : index
    // Update the single source of truth; currentAudioTrack (list index) derives.
    videoPlayerStore.currentAudioStreamIndex = streamIndex
    persistTrackPreferences({
      selected_audio_track_index: streamIndex,
      selected_audio_language: track.language || null,
    })
    logger.debug('[AudioTrack] Switch requested:', track.label, 'streamIndex:', streamIndex)

    // Delegate to consumer so PlayPage can retranscode with the new audio track
    onChangeAudioTrack(streamIndex)
  }

  // Keep the check mark on the playing stream until the replacement is ready.
  const selectQuality = (index) => {
    const level = qualityLevels.value[index]
    if (!level || level.is_available === false || level.source === 'release') return
    if (level.source === 'transcode' || level.file_guid) onSelectQuality(level)
  }

  watch(
    [getContentId, () => videoPlayerStore.currentMediaSourceId],
    ([contentId, sourceId], _, onCleanup) => {
      if (!contentId || !getContentType()) return
      audioTracks.value = []
      subtitleTracks.value = []
      options.value = []
      currentSubtitle.value = null
      const request = new AbortController()
      onCleanup(() => {
        request.abort()
        trackTimers.clearAll()
        resetSubtitles()
      })
      void loadTracks(contentId, sourceId, request.signal)
    },
    { immediate: true },
  )

  watch(
    getPlayer,
    (player, _, onCleanup) => {
      if (!player) return
      const restore = () => {
        // A quality change drops the attached tracks but keeps the same file.
        for (const cached of remoteSubtitleTracks.values()) cached.track = null
        if (!captionRequest && !pendingSubtitle && currentSubtitle.value != null)
          void selectSubtitle(currentSubtitle.value, { persist: false })
      }
      const onMetadata = () => {
        if (pendingSubtitle) void selectSubtitle(pendingSubtitle.index, pendingSubtitle)
      }
      restore()
      player.on('loadstart', restore)
      player.on('loadedmetadata', onMetadata)
      onCleanup(() => {
        resetSubtitles()
        if (!player.isDisposed?.()) {
          player.off('loadstart', restore)
          player.off('loadedmetadata', onMetadata)
        }
      })
    },
    { immediate: true },
  )

  return {
    audioTracks,
    subtitleTracks,
    qualityLevels,
    currentAudioTrack,
    currentSubtitle,
    currentQuality,
    selectAudioTrack,
    selectSubtitle,
    selectQuality,
  }
}
