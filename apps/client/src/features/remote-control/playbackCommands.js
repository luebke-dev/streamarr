// Both handoff and playback on a selected device use this wire format.
export function playCommandPayload(options) {
  const mediaType = options.mediaType ?? options.media_type
  const replacement = options.replaceMediaId ?? options.replace_media_id
  return {
    item_ids: options.item_ids || [],
    ...(mediaType && { media_type: mediaType }),
    ...(mediaType === 'audio' && options.music && { music: options.music }),
    ...(replacement && { replace_media_id: replacement }),
    play_command: options.playCommand || options.play_command || 'play_now',
    start_index: options.startIndex ?? options.start_index,
    start_position_seconds: options.startPositionSeconds ?? options.start_position_seconds,
    media_source_id: options.mediaSourceId || options.media_source_id,
    audio_stream_index: options.audioStreamIndex ?? options.audio_stream_index,
    subtitle_stream_index: options.subtitleStreamIndex ?? options.subtitle_stream_index,
  }
}

// A saved device session calls this field repeat_mode. Commands and the
// local audio player both use repeat. Do not copy queue items into options.
export function musicQueueSettings(queue) {
  if (!queue) return
  const { order, repeat, repeat_mode, radio_seed, local_only } = queue
  const settings = { order, repeat: repeat ?? repeat_mode, radio_seed, local_only }
  return Object.values(settings).some(Boolean) ? settings : undefined
}

export function musicPlayOptions(queue, seconds, replaceMediaId) {
  const music = musicQueueSettings(queue)
  return {
    mediaType: 'audio',
    startIndex: queue.index,
    startPositionSeconds: seconds,
    ...(music && { music }),
    ...(replaceMediaId && { replaceMediaId }),
  }
}

// A start may arrive in the library, a full-screen player or its floating view.
// Those views choose push/replace; the selected item and tracks must be identical.
export function videoPlayRoute(command, payload) {
  let id
  let query
  if (command === 'play' || command === 'play_media') {
    id = payload.media_guid
    query = { type: payload.media_type || 'movie' }
    if (payload.file_guid) query.media_source_id = payload.file_guid
  } else if (command === 'play_command' && payload.media_type !== 'audio') {
    const ids = payload.item_ids
    if (!Array.isArray(ids)) return null
    const index = payload.start_index ?? 0
    if (!Number.isInteger(index)) return null
    id = ids[index]
    query = { play_command: payload.play_command || 'play_now' }
    if (payload.media_source_id) query.media_source_id = payload.media_source_id
    if (payload.start_position_seconds != null) query.t = String(payload.start_position_seconds)
    for (const key of ['audio_stream_index', 'subtitle_stream_index']) {
      if (payload[key] != null) query[key] = String(payload[key])
    }
  }
  if (typeof id !== 'string' || !id) return null
  return { path: '/play/' + encodeURIComponent(id), query }
}
