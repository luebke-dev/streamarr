export function musicLevels(prefs = {}) {
  const continuous = prefs?.music_gapless !== false
  return {
    continuous,
    crossfade: continuous
      ? Math.max(0, Math.min(12, Number(prefs?.music_crossfade_seconds) || 0))
      : 0,
    gain: ['track', 'album'].includes(prefs?.music_replaygain) ? prefs.music_replaygain : 'off',
    autoplay: prefs?.music_autoplay === true,
  }
}

// Bound volume to the media element range. Positive gain requires a known peak.
export function playbackVolume(player, track = player.currentTrack) {
  const { volume, listening } = player
  const gain = track?.replayGain
  if (!gain || track.bookGuid || listening.gain === 'off') return volume
  const level = listening.gain === 'album' && Number.isFinite(gain.album_db) ? 'album' : 'track'
  const db = gain[level + '_db']
  if (!Number.isFinite(db) || db < -60 || db > 30) return volume
  const peak = gain[level + '_peak']
  const ceiling = Number.isFinite(peak) && peak > 0 && peak <= 16 ? 1 / peak : 1
  return Math.min(1, volume * Math.min(ceiling, 10 ** (db / 20)))
}

export function releaseAudioUrl(url) {
  if (url?.startsWith('blob:')) URL.revokeObjectURL(url)
}

export function unloadAudio(audio) {
  if (!audio) return
  const url = audio.src
  audio.pause()
  audio.removeAttribute?.('src')
  audio.load?.()
  releaseAudioUrl(url)
}

/** A staged or retiring element must never update playback state or progress. */
export function bindAudio(player, audio) {
  function on(event, handler) {
    audio.addEventListener(event, () => {
      if (player._audio === audio && player.currentTrack) handler()
    })
  }
  on('timeupdate', () => {
    if (audio.error || player.statusMessage === 'reconnecting') return
    player.currentTime = audio.currentTime
    if (!audio.ended && !audio.paused) {
      player._maybeReportProgress()
      player._transitions?.tick()
    }
  })
  on('durationchange', () => {
    if (Number.isFinite(audio.duration)) player.duration = audio.duration
  })
  on('ended', () => {
    if (audio.ended && !audio.error && player.statusMessage !== 'reconnecting')
      player._onTrackEnded()
  })
  on('playing', () => {
    if (audio.paused) return
    if (!player.isPlaying) player._lastProgressReport = null
    player.statusMessage = null
    player.isPlaying = true
    player.isLoading = false
    player._transitions?.tick()
  })
  on('pause', () => {
    if (!audio.paused || audio.error || player.statusMessage === 'reconnecting') return
    if (!audio.ended) {
      player._transitions?.pause()
      player._flushProgress('pause')
      player.isPlaying = false
    }
  })
  on('waiting', () => {
    if (!audio.paused) player.isLoading = true
  })
  on('error', () => {
    if (player.isVisible && audio.getAttribute('src')) player._handleAudioError()
  })
}
