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
