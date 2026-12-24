import { computed, shallowRef, watch } from 'vue'
import { notificationArtwork } from 'src/features/library/artwork/usePosterSource'
import { controlMusic, musicPlaybackState } from './musicConnect'
import { androidAudioControls } from 'src/platform/android/media'

// Keep the existing queue and decoder. Android receives metadata, never a playback URL.
export function watchAndroidAudio(auth, player, plugin = androidAudioControls()) {
  if (!plugin) {
    return { active: computed(() => player.hasTrack), stop: () => {} }
  }

  const session = shallowRef(null)
  let pendingClose
  const key = () => player.currentTrack?.guid && `${player._loadId}:${player.currentTrack.guid}`
  const listener = plugin.addListener('audio:command', (event) => {
    const active = session.value
    if (
      !active ||
      active.owner !== auth.user?.guid ||
      active.key !== event.key ||
      key() !== event.key
    )
      return
    if (event.command === 'next' && !player.hasNext) return
    if (event.command === 'previous' && !player.hasPrevious) return
    controlMusic(player, event.command, { position: event.position })
  })

  function clear() {
    clearTimeout(pendingClose)
    if (!session.value) return
    session.value = null
    plugin.audioMedia({}).catch(() => {})
  }

  function publish() {
    const track = player.currentTrack
    const state = session.value
    if (!state || state.owner !== auth.user?.guid || state.key !== key()) return
    const duration = Number.isFinite(player.duration) ? player.duration : 0
    const data = {
      key: state.key,
      title: track.title,
      artist: track.artist || '',
      album: track.albumTitle || '',
      book: Boolean(track.bookGuid),
      speed: track.bookGuid ? player.bookSpeed : 1,
      playing: player.isPlaying,
      buffering: player.isPlaying && player.isLoading,
      position: player.currentTime,
      duration,
      previous: player.hasPrevious,
      next: player.hasNext,
    }
    if (state.attachCover) {
      data.art = state.art
      state.attachCover = false
    }
    const cachedArt = state.art
    plugin
      .audioMedia(data)
      .then((result) => {
        // A video can temporarily replace this Android session. Restore its
        // cover without another HTTP request when the same song resumes.
        if (
          result?.created &&
          !data.art &&
          cachedArt &&
          state === session.value &&
          state.art === cachedArt
        ) {
          state.attachCover = true
          publish()
        }
      })
      .catch(() => {
        if (state === session.value && data.art) state.attachCover = true
      })
  }

  const stop = watch(
    [
      () => auth.user?.guid,
      key,
      () => player.isPlaying,
      () => player.isLoading,
      () => player.error,
      () => player.currentTrack?.title,
      () => player.currentTrack?.artist,
      () => player.currentTrack?.albumTitle,
      () => player.currentTrack?.albumArt,
      () => player.duration,
      () => Math.floor(player.currentTime),
      () => player.hasPrevious,
      () => player.hasNext,
      () => player.bookSpeed,
      () => player.requestedTrack,
      () => player.statusMessage,
    ],
    ([owner, id]) => {
      clearTimeout(pendingClose)
      const playback = musicPlaybackState(player)
      if (!owner || playback === 'stopped') return clear()
      if (session.value?.owner !== owner) clear()
      // WebView emits timeupdate and pause before ended. Keep one foreground
      // service until the queue selects the next item and it starts playing.
      if (playback === 'switching' || !id || (session.value?.key !== id && !player.isPlaying)) {
        if (session.value && (player.isLoading || playback === 'switching')) {
          // Allow a normal play request its full timeout. A server-side
          // download has a separate status and releases the card immediately.
          pendingClose = setTimeout(clear, 10_000)
          return
        }
        return clear()
      }
      if (session.value?.key !== id) session.value = { owner, key: id }
      const state = session.value
      const cover = player.currentTrack.albumArt
      if (cover && state.cover !== cover) {
        state.cover = cover
        state.art = null
        notificationArtwork(cover).then((art) => {
          if (art && state === session.value && state.cover === cover && key() === id) {
            state.art = art
            state.attachCover = true
            publish()
          }
        })
      }
      publish()
    },
    { immediate: true },
  )
  function dispose() {
    stop()
    clear()
    void Promise.resolve(listener)
      .then((handle) => handle?.remove())
      .catch(() => {})
  }
  return { active: computed(() => Boolean(session.value)), stop: dispose }
}
