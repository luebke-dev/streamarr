// The signed /api/stream/file URL has no extension. Video.js selects a
// playback engine before making a request, so use the negotiated file.
const types = {
  mp4: 'video/mp4',
  m4v: 'video/mp4',
  webm: 'video/webm',
  mkv: 'video/x-matroska',
  ogv: 'video/ogg',
  ogg: 'video/ogg',
  mov: 'video/quicktime',
  mp3: 'audio/mpeg',
  m4a: 'audio/mp4',
  flac: 'audio/flac',
}

export function playbackMimeType(playback, files = [], music = false) {
  if (playback?.session_id && !playback.direct_play && !playback.direct_file_url) {
    return 'application/x-mpegURL'
  }
  const source = playback?.stream_info?.source_file
  const id = playback?.media_source_id || source?.file_guid
  const selected = id ? files?.find((f) => (f.guid || f.file_guid) === id) : files?.[0]
  for (const file of [source, selected]) {
    const name = file?.file_name || file?.filename || file?.file_path || file?.path || file?.format
    const extension = String(name || '')
      .split('.')
      .pop()
      .toLowerCase()
    if (Object.hasOwn(types, extension)) {
      if (extension === 'ogg' && music) return 'audio/ogg'
      return types[extension]
    }
  }
  return music ? 'audio/mpeg' : 'video/mp4'
}

// Both a fresh play and an HLS switch commit the same session fields. A switch
// can omit the selected track or file when it hasn't changed.
export function applyStreamSource(
  state,
  response,
  { url = response.direct_file_url || '', position = 0, source = null, preserveAudio = false } = {},
) {
  state.playToken.value = response.token || ''
  state.sessionId.value = response.session_id || ''
  state.streamInfo.value = response.stream_info || null
  state.playbackMethod.value =
    response.playback_method || (response.direct_play ? 'direct_play' : null)
  state.directStreamUrl.value = url
  state.transcodeStartPosition.value = response.start_position ?? position
  state.streamPosition.value = 0
  state.currentMediaSourceId.value =
    response.media_source_id || response.stream_info?.source_file?.file_guid || source
  if (!preserveAudio && response.audio_track != null)
    state.currentAudioStreamIndex.value = response.audio_track
}
