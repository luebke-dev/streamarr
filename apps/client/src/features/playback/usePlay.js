/**
 * Unified Play & Streaming Composable
 *
 * Provides methods to interact with the unified /api/play and /api/stream endpoints
 * for playing all media types (movies, shows, games, music).
 */

import { api } from 'src/shared/api/client'
import { logger } from 'src/shared/utils/logger'
import { approvalParams, bindApproval } from './approval'
import { connectionBudget } from './connectionBudget'
import { getServerUrl } from 'src/platform/authStorage'
import { getCodecCapabilities } from 'src/platform/capabilities'

function applyConnectionBudget(params) {
  // A local resource timing measurement says nothing about a remote renderer.
  if (params.profile_id || params.device_guid) return
  const budget = connectionBudget(getServerUrl(window.location.origin))
  if (budget) params.client_max_bitrate = Math.min(params.client_max_bitrate || budget, budget)
}

/**
 * Start playback for a media item.
 *
 * Backend behavior (status field in response):
 *   'ready'       → file is available, play token included → start playback
 *   'downloading' → release was found and download started → poll until 'ready'
 *   'searching'   → wait for candidate discovery and ask once more
 *   'confirm_quality' → ask the viewer before downloading or opening this edition
 *
 * Automatically detects and sends client codec capabilities to the server.
 *
 * @param {string} mediaId - Media item GUID
 * @param {Object} options - Playback options
 * @param {string} options.video_codec - Video codec preference (h264, h265, vp9)
 * @param {string} options.audio_codec - Audio codec preference (aac, mp3, opus)
 * @param {string} options.resolution - Resolution preference (1080p, 720p, 480p)
 * @param {string|string[]} options.supported_containers - Supported source containers
 * @param {number} options.client_max_bitrate - Maximum source bitrate in bits per second
 * @param {number} options.max_bitrate - Maximum source bitrate in kbps
 * @param {number} options.crf - Constant Rate Factor for quality (18-28, lower = better quality)
 * @param {string} options.audio_language - Preferred audio language (ISO 639-1 code)
 * @param {string} options.subtitle_language - Preferred subtitle language (ISO 639-1 code)
 * @param {number} options.start_position - Start position in seconds (for resume)
 * @param {string} options.media_source_id - Media file GUID to play
 * @param {string} options.confirmed_quality - Source GUID accepted for this start
 * @param {number} options.audio_track - Audio stream index to use
 * @param {number} options.subtitle_stream_index - Subtitle stream index to use
 * @returns {Promise} Play response with token, session_id, duration, etc.
 */
export async function startPlayback(mediaId, options = {}) {
  // Detect client codec capabilities
  const capabilities = await getCodecCapabilities()

  // The Web player cannot reliably switch embedded tracks in a direct MP4.
  const params = { direct_audio_tracks: options.direct_audio_tracks === true }

  for (const key of ['video_codecs', 'audio_codecs', 'containers']) {
    const param = 'supported_' + key
    const values = options[param] || capabilities[key]
    if (values?.length || Array.isArray(options[param])) {
      params[param] = Array.isArray(values) ? values.join(',') : values
    }
  }
  const resolution = options.client_max_resolution || capabilities.max_resolution
  if (resolution) params.client_max_resolution = resolution
  const explicitMaxBitrate = options.client_max_bitrate ?? options.max_bitrate
  if (explicitMaxBitrate) {
    const maxBitrate = Number(explicitMaxBitrate)
    if (Number.isFinite(maxBitrate) && maxBitrate > 0) {
      params.client_max_bitrate =
        options.client_max_bitrate !== undefined || maxBitrate >= 100000
          ? Math.round(maxBitrate)
          : Math.round(maxBitrate * 1000)
    }
  }
  if (options.profile_id) params.profile_id = options.profile_id
  if (options.device_guid) params.device_guid = options.device_guid
  applyConnectionBudget(params)

  // Add optional parameters if provided (these override auto-detection)
  if (options.video_codec) params.video_codec = options.video_codec
  if (options.video_bitrate) params.video_bitrate = options.video_bitrate
  if (options.audio_codec) params.audio_codec = options.audio_codec
  if (options.resolution) params.resolution = options.resolution
  if (options.crf) params.crf = options.crf
  if (options.audio_language) params.audio_language = options.audio_language
  if (options.subtitle_language) params.subtitle_language = options.subtitle_language
  if (options.start_position) params.start_position = options.start_position
  if (options.direct_file_seek) params.direct_file_seek = true
  if (options.media_source_id) params.media_source_id = options.media_source_id
  if (options.confirmed_quality) params.confirmed_quality = options.confirmed_quality
  if (options.audio_track !== undefined && options.audio_track !== null) {
    params.audio_track = options.audio_track
  }
  if (options.subtitle_stream_index !== undefined && options.subtitle_stream_index !== null) {
    params.subtitle_stream_index = options.subtitle_stream_index
  }

  return requestPlayback(mediaId, params)
}

// Music plays in an audio element on every platform. Its decoder capabilities
// differ from the native video player, but it uses the same server endpoint.
export async function requestPlayback(mediaId, params) {
  const grant = approvalParams(mediaId)
  const response = await api.post(`/api/play/${mediaId}`, null, { params: { ...params, ...grant } })
  bindApproval(mediaId, response.data, grant.access_request)
  return response.data
}

/**
 * Seek to a specific position during playback
 * Creates a new transcoding session starting from the seek position
 *
 * @param {string} mediaId - Media item GUID
 * @param {number} position - Position to seek to in seconds
 * @param {string} currentSessionId - Current session ID to terminate (optional)
 * @param {Object} options - Same options as startPlayback
 * @returns {Promise} New play response with updated token and session_id
 */
export async function seekPlayback(mediaId, position, currentSessionId = null, options = {}) {
  const params = {
    position,
    old_session_id: currentSessionId,
    ...options,
  }

  applyConnectionBudget(params)
  const grant = currentSessionId ? approvalParams(mediaId, currentSessionId) : {}
  const response = await api.post(`/api/play/${mediaId}/seek`, null, {
    params: { ...params, ...grant },
  })
  bindApproval(mediaId, response.data, grant.access_request, currentSessionId)
  return response.data
}

export async function getMediaStreams(contentId, sourceId, signal) {
  const params = sourceId ? { media_source_id: sourceId } : undefined
  return (await api.get(`/api/media/${contentId}/streams`, { timeout: 10000, params, signal })).data
}

/**
 * Get generated trickplay sprite metadata for a streaming session.
 *
 * @param {string} sessionId - Streaming session ID
 * @param {string} token - Play token
 * @returns {Promise<Object>} Trickplay manifest with sprite URLs and grid metadata
 */
export async function getTrickplayManifest(sessionId, token) {
  const response = await api.get(`/api/stream/${sessionId}/trickplay`, {
    params: { token },
    _skipAuthRetry: true,
  })
  return response.data
}

/**
 * Get HLS playlist URL for a streaming session
 *
 * @param {string} sessionId - Streaming session ID
 * @param {string} token - Play token
 * @returns {string} Full URL to HLS playlist
 */
export function getPlaylistUrl(sessionId, token) {
  return streamUrl(`${sessionId}/playlist.m3u8`, token)
}

/**
 * Get a token-backed direct media file URL.
 *
 * @param {string} token - Play token
 * @returns {string} Full URL to the direct media file stream
 */
export function getDirectFileUrl(token) {
  return streamUrl('file', token)
}

export function getAudioFileUrl(token) {
  return streamUrl('audio/file', token)
}

// Native players and HTML audio bypass the Axios request interceptor.
// Resolve the active LAN/Link route each time a source is opened.
function streamUrl(path, token) {
  const baseUrl = getServerUrl(window.location.origin).replace(/\/+$/, '')
  return `${baseUrl}/api/stream/${path}?token=${encodeURIComponent(token)}`
}

/**
 * Check if a specific position is available on the server (already transcoded)
 *
 * @param {string} sessionId - Streaming session ID
 * @param {string} token - Play token
 * @param {number} position - Absolute position in seconds to check
 * @param {number} startPosition - Transcode start position in seconds
 * @param {number} segmentDuration - Segment duration in seconds (default 6)
 * @returns {Promise<Object>} Object with available (bool), segment_index, stream_position
 */
export async function checkPositionAvailable(
  sessionId,
  token,
  position,
  startPosition = 0,
  segmentDuration = 6.0,
) {
  const response = await api.get(`/api/stream/${sessionId}/check-position`, {
    params: {
      token,
      position,
      start_position: startPosition,
      segment_duration: segmentDuration,
    },
    _skipAuthRetry: true,
  })
  return response.data
}

/**
 * Stop streaming and cleanup resources
 * Terminates transcoding container and removes temporary files
 * Also deletes the source media file from disk and database by default
 *
 * @param {string} sessionId - Streaming session ID
 * @param {string} token - Play token
 * @param {boolean} deleteLibraryFile - Whether to delete source media file (default: true)
 * @returns {Promise} Confirmation response with cleanup details
 */
export async function stopStreaming(sessionId, token, deleteLibraryFile = true) {
  const response = await api.delete(`/api/stream/${sessionId}`, {
    headers: {
      Authorization: `Bearer ${token}`,
    },
    params: {
      delete_library_file: deleteLibraryFile,
    },
    _skipAuthRetry: true,
  })
  return response.data
}

// A superseded or unusable transcode must not mark the media as consumed.
export async function releaseStreamSession(id, token) {
  if (!id || !token) return
  try {
    await stopStreaming(id, token, false)
  } catch {
    logger.debug('Could not release unused streaming session')
  }
}

/**
 * Download HLS playlist for a session (for debugging/testing)
 *
 * @param {string} sessionId - Streaming session ID
 * @param {string} token - Play token
 * @returns {Promise<string>} Playlist content
 */
export async function fetchPlaylist(sessionId, token) {
  const response = await api.get(`/api/stream/${sessionId}/playlist.m3u8`, {
    params: { token },
    responseType: 'text',
  })
  return response.data
}

// Resolution constants
export const Resolutions = {
  '4K': '2160p',
  '1080P': '1080p',
  '720P': '720p',
  '480P': '480p',
}

// Availability status constants
export const AvailabilityStatus = {
  UNKNOWN: 'unknown',
  AVAILABLE: 'available',
  DOWNLOADABLE: 'downloadable',
  UNAVAILABLE: 'unavailable',
  MISSING: 'missing',
  DOWNLOADING: 'downloading',
}
