import { realPlayerTime } from 'src/features/playback/progress/playbackPosition'

// The caller owns navigation (including the floating player). Native players
// accept relative seeks and volume in percent. Video.js uses an absolute time
// on a potentially trimmed timeline and volume in the range 0..1.
export async function controlVideo(
  { native, web, router, onNativeVolume, onTrackOptions, onSeek, next, previous, offset, duration },
  command,
  payload = {},
  target = null,
) {
  if (target) return router.replace(target)
  if (command === 'stop') {
    if (native) await native.stop()
    return router.back()
  }
  if (command === 'next') return next()
  if (command === 'previous') return previous()
  if (command === 'playback_options') {
    if (Number.isInteger(payload.audio_track) || Number.isInteger(payload.subtitle_track))
      return onTrackOptions(payload)
    return
  }
  if (!native && (!web || web.isDisposed?.())) return

  switch (command) {
    case 'pause':
      return native ? native.setPaused(true) : web.pause()
    case 'resume':
    case 'play':
      return native ? native.setPaused(false) : web.play()
    case 'mute':
      if (!native) web.muted(!web.muted())
      return
    case 'volume': {
      if (!Number.isFinite(payload.level)) return
      const level = Math.min(1, Math.max(0, payload.level))
      if (!native) return web.volume(level)
      await native.setTrackProperty('volume', level * 100)
      onNativeVolume?.(level)
      return
    }
    case 'seek': {
      const { position } = payload
      if (!Number.isFinite(position) || position < 0) return
      return native ? native.seek(position, false) : onSeek(position)
    }
    case 'skip_forward':
    case 'skip_backward': {
      const seconds = Number.isFinite(payload.seconds) && payload.seconds > 0 ? payload.seconds : 10
      const delta = command === 'skip_forward' ? seconds : -seconds
      if (native) return native.seek(delta, true)
      return onSeek(Math.max(0, realPlayerTime(web, offset, duration) + delta))
    }
  }
}
