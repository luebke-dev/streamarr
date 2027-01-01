import { DEFAULT_TRANSCODE_OPTIONS, transcodeResolution } from './controls/usePlayerControls'

function first(value) {
  return Array.isArray(value) ? value[0] : value
}

export function startNumber(param) {
  const value = first(param)
  if (value == null || value === '') return null
  const parsed = Number(value)
  return Number.isFinite(parsed) && parsed >= 0 ? parsed : null
}

// A zero explicitly requested by a remote control wins over viewing history.
export function playbackRequest(
  query,
  { recoveryPosition, lastPosition, confirmedQuality, savedAudio } = {},
) {
  const options = { ...DEFAULT_TRANSCODE_OPTIONS }
  if (confirmedQuality) options.confirmed_quality = confirmedQuality
  for (const key of ['profile_id', 'device_guid', 'media_source_id']) {
    const value = first(query[key])
    if (value) options[key] = String(value)
  }
  const override = startNumber(recoveryPosition) ?? startNumber(query.t)
  if (override != null) options.start_position = override
  else if (lastPosition > 0) options.start_position = lastPosition
  const audio = startNumber(query.audio_stream_index) ?? savedAudio
  if (audio != null) options.audio_track = audio
  const subtitle = startNumber(query.subtitle_stream_index)
  if (subtitle != null) options.subtitle_stream_index = subtitle
  return { options, override }
}

export function restartRequest(previous, seconds, { source, native, paused, height, fallback }) {
  const options = { ...previous, start_position: seconds }
  if (native) options.startPaused = paused
  if (source) options.media_source_id = source
  // undefined preserves the negotiated level, null returns to automatic.
  if (height) {
    options.resolution = transcodeResolution(height)
    options.client_max_resolution = height === 2160 ? '4k' : height + 'p'
  } else if (height === null) {
    delete options.resolution
    delete options.client_max_resolution
  }
  if (fallback)
    Object.assign(options, {
      video_codec: 'h264',
      audio_codec: 'aac',
      supported_video_codecs: 'h264',
      supported_audio_codecs: 'aac',
      supported_containers: 'mp4',
    })
  return options
}
