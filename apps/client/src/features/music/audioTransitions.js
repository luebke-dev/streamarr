import { markRaw } from 'vue'
import { playbackVolume, releaseAudioUrl, unloadAudio } from './audioElements'

// Only one additional media element is retained. The next URL is requested
// close to the boundary so it will not expire halfway through a long queue.
export function createTransitions(player) {
  let slot = null
  let tail = null
  let timer = null
  let ramp = null

  function finishTail() {
    clearInterval(ramp)
    ramp = null
    if (tail) {
      unloadAudio(tail.audio)
      tail = null
    }
    if (player._audio) player._audio.volume = playbackVolume(player)
  }

  function adjustVolume() {
    if (!tail) {
      if (player._audio) player._audio.volume = playbackVolume(player)
      return
    }
    // Use media clocks rather than a fixed timer step. Timers may be throttled
    // while Android is showing a lock screen.
    const left = tail.audio.duration - tail.audio.currentTime
    if (tail.audio.ended || tail.audio.error || !(left > 0) || player._audio.paused) {
      finishTail()
      return
    }
    const ratio = Math.min(1, left / tail.duration)
    tail.audio.volume = playbackVolume(player, tail.track) * ratio
    player._audio.volume = playbackVolume(player) * (1 - ratio)
  }

  function invalidate() {
    clearTimeout(timer)
    const previous = slot
    slot = null
    if (previous?.audio) unloadAudio(previous.audio)
  }

  function pause() {
    clearTimeout(timer)
    if (slot?.starting) invalidate()
    finishTail()
  }

  function reset() {
    invalidate()
    finishTail()
  }

  function matches(pending) {
    return (
      pending === slot &&
      pending.load === player._loadId &&
      pending.index === player.nextSongIndex &&
      player.queue[pending.index] === pending.track
    )
  }

  async function prepare(pending) {
    const { track, load } = pending
    try {
      const url = await player._getAudioUrl(track, load, true)
      if (!url || !matches(pending)) {
        releaseAudioUrl(url)
        return
      }
      const audio = markRaw(new Audio())
      pending.audio = audio
      audio.preload = 'auto'
      audio.volume = 0
      audio.src = url
      audio.load()
      tick()
    } catch {
      // The active track is unaffected. A normal advance can retry the source.
      if (slot === pending) pending.failed = true
    }
  }

  function promote(pending, fade) {
    const old = player._audio
    const track = player.currentTrack
    const left = old.duration - old.currentTime
    slot = null
    clearTimeout(timer)
    player._acceptPreparedTrack(pending.index, pending.audio)
    if (fade && !old.ended && left > 0) {
      tail = { audio: old, track, duration: left }
      ramp = setInterval(adjustVolume, 32)
    } else {
      unloadAudio(old)
    }
    adjustVolume()
  }

  async function startFade(pending) {
    pending.starting = true
    pending.audio.volume = 0
    try {
      await pending.audio.play()
      if (matches(pending) && !player._audio.paused) promote(pending, true)
      else if (pending === slot) invalidate()
    } catch {
      if (pending === slot) pending.failed = true
    }
  }

  function tick() {
    const current = player._audio
    if (
      !current ||
      current.ended ||
      current.paused ||
      current.error ||
      !player.currentTrack ||
      player.currentTrack.bookGuid ||
      player.statusMessage === 'reconnecting'
    )
      return
    if (tail) {
      adjustVolume()
      if (tail) return
    }
    const remaining = current.duration - current.currentTime
    if (!Number.isFinite(remaining) || remaining <= 0) return
    const { continuous, crossfade } = player.listening
    if (slot && !matches(slot)) invalidate()
    if (remaining > Math.max(18, crossfade + 10)) return
    const index = player.nextSongIndex
    if (index == null) {
      void player._extendRadio()
      return
    }
    if (!continuous) return
    if (!slot) {
      slot = { index, track: player.queue[index], load: player._loadId }
      void prepare(slot)
      return
    }
    if (
      !slot.audio ||
      slot.failed ||
      slot.starting ||
      slot.audio.error ||
      slot.audio.readyState < 2
    )
      return
    const fade = Math.min(crossfade, current.duration / 2, slot.audio.duration / 2)
    if (!(fade > 0)) return
    clearTimeout(timer)
    if (remaining <= fade) void startFade(slot)
    else if (remaining - fade < 1) timer = setTimeout(tick, Math.max(16, 1000 * (remaining - fade)))
  }

  function advance() {
    finishTail()
    if (!slot?.audio || slot.failed || slot.audio.error || !matches(slot)) return false
    const pending = slot
    promote(pending, false)
    // Keep the browser's media session alive by starting playback synchronously
    // in the ended callback, before another network or application round-trip.
    if (!pending.starting || pending.audio.paused) void player.resume()
    return true
  }

  return { tick, advance, reset, pause, adjustVolume, invalidate }
}
