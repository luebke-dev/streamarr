import { onBeforeUnmount, shallowRef, watch } from 'vue'
import { usePosterSource } from 'src/features/library/artwork/usePosterSource'
import { historyPosterUrl } from 'src/shared/utils/posterUrls'
import { androidAudioControls } from 'src/platform/android/media'

// Audio and video share browser media keys. An older view unmounting must
// never clear the handlers belonging to a newer playback.
function useSystemMedia(artwork) {
  let metadata
  const actions = new Set()

  function ownsSession() {
    return metadata && navigator.mediaSession?.metadata === metadata
  }
  function applyArtwork(url) {
    if (ownsSession()) metadata.artwork = url ? [{ src: url }] : []
  }
  watch(artwork, applyArtwork)

  function setAction(name, handler) {
    try {
      navigator.mediaSession.setActionHandler(name, handler || null)
      if (handler) actions.add(name)
    } catch {
      // WebKit supports only a subset of the action types.
    }
  }

  function publish(info, handlers) {
    if (!navigator.mediaSession || typeof MediaMetadata === 'undefined') return
    metadata = new MediaMetadata(info)
    navigator.mediaSession.metadata = metadata
    applyArtwork(artwork.value)
    for (const [name, handler] of Object.entries(handlers)) setAction(name, handler)
  }

  function clear() {
    if (ownsSession()) {
      for (const action of actions) setAction(action, null)
      navigator.mediaSession.metadata = null
      navigator.mediaSession.playbackState = 'none'
      navigator.mediaSession.setPositionState?.()
    }
    actions.clear()
    metadata = null
  }
  onBeforeUnmount(clear)
  return { publish, clear, ownsSession }
}

export function useMediaSession({
  contentInfo,
  contentType,
  videoJsPlayer,
  playNextEpisode,
  playPreviousEpisode,
  getTmdbImageUrl,
}) {
  const artworkSource = shallowRef(null)
  const { publish } = useSystemMedia(usePosterSource(artworkSource))
  function seekBy(offset) {
    const video = videoJsPlayer.value
    if (video) video.currentTime(Math.max(0, video.currentTime() + offset))
  }
  function setupMediaSession() {
    if (!navigator.mediaSession) return
    const media = contentInfo.value
    const episode = contentType.value === 'episode'
    artworkSource.value =
      historyPosterUrl({ media_item: media }) ||
      getTmdbImageUrl(media?.poster_path || media?.still_path, 'w500')
    publish(
      {
        title: media?.title || media?.name || 'Unknown',
        artist: episode ? media?.show_name || '' : '',
        album: episode ? 'Season ' + (media?.season_number || '') : '',
      },
      {
        play: () => videoJsPlayer.value?.play(),
        pause: () => videoJsPlayer.value?.pause(),
        nexttrack: episode ? () => playNextEpisode() : null,
        previoustrack: episode ? () => playPreviousEpisode() : null,
        seekforward: ({ seekOffset }) => seekBy(seekOffset || 10),
        seekbackward: ({ seekOffset }) => seekBy(-(seekOffset || 10)),
        seekto: ({ seekTime }) => videoJsPlayer.value?.currentTime(seekTime),
      },
    )
  }
  return { setupMediaSession }
}

export function useAudioSession(player, artwork) {
  // The Android shell uses its foreground Media3 session, including outside MainLayout.
  if (androidAudioControls()) return
  const { publish, clear, ownsSession } = useSystemMedia(artwork)
  watch(
    [() => player.currentTrack, () => player.isPlaying],
    ([track, playing], old) => {
      if (!track) return clear()
      if (playing && (!ownsSession() || track !== old?.[0])) {
        publish(
          {
            title: track.title,
            artist: track.artist || '',
            album: track.albumTitle || '',
          },
          {
            play: () => player.resume(),
            pause: () => player.pause(),
            nexttrack: () => player.next(),
            previoustrack: () => player.previous(),
            seekforward: ({ seekOffset }) => player.seek(player.currentTime + (seekOffset || 10)),
            seekbackward: ({ seekOffset }) => player.seek(player.currentTime - (seekOffset || 10)),
            seekto: ({ seekTime }) => player.seek(seekTime),
          },
        )
      }
      if (ownsSession()) navigator.mediaSession.playbackState = playing ? 'playing' : 'paused'
    },
    { immediate: true },
  )
  watch(
    [
      () => Math.floor(player.currentTime),
      () => player.duration,
      () => player.bookSpeed,
      () => player.isPlaying,
    ],
    () => {
      const duration = player.duration
      if (!ownsSession() || !(duration > 0) || !Number.isFinite(duration)) return
      navigator.mediaSession.setPositionState?.({
        duration,
        position: Math.min(duration, Math.max(0, player.currentTime)),
        playbackRate: player.currentTrack?.bookGuid ? player.bookSpeed : 1,
      })
    },
    { immediate: true },
  )
}
