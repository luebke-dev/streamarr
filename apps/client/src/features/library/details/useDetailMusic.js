import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { useQuasar } from 'quasar'
import { useAudioPlayerStore } from 'src/features/music/audioPlayer'
import { useRemoteControlStore } from 'src/features/remote-control/remoteControl'
import { resolveMusicSelection, playTracks } from 'src/features/music/musicPlayback'
import { formatTime } from 'src/shared/composables/useMediaFormatters'
import {
  formatTrackDuration,
  groupAlbumTracks,
  playerTrack,
  trackSeconds,
} from 'src/features/music/musicTracks'
import { logger } from 'src/shared/utils/logger'

export function useDetailMusic({ mediaItem, parentItem, showItem, children, getPosterUrl }) {
  const player = useAudioPlayerStore()
  const remote = useRemoteControlStore()
  const $q = useQuasar()
  const { t } = useI18n()
  const groupedTracks = computed(() => groupAlbumTracks(children.value))
  const albumLength = computed(() => {
    const durations = children.value.map(trackSeconds)
    if (!durations.length || !durations.every((seconds) => seconds > 0)) return ''
    return formatTime(Math.floor(durations.reduce((total, seconds) => total + seconds, 0)))
  })
  const isMultiDisc = computed(
    () => groupedTracks.value.length > 1 || groupedTracks.value[0]?.discNumber > 1,
  )
  const canQueue = computed(
    () => !!player.currentTrack && !player.currentTrack.bookGuid && !remote.hasRemoteTarget,
  )
  const activeSong = computed(() => (player.isPlaying ? player.currentTrack?.guid : null))

  async function musicSelection(selected, artistTracks, localOnly = false) {
    const item = mediaItem.value
    const tracks = await resolveMusicSelection(item, {
      selected,
      localOnly,
      artistTracks,
      children: children.value,
      albumDiscs: groupedTracks.value,
      parent: parentItem.value,
      grandparent: showItem.value,
      getPosterUrl,
    })
    return mediaItem.value?.guid === item.guid ? tracks : null
  }

  async function playTrack(selected, artistTracks, once = false) {
    try {
      const tracks = await musicSelection(selected, artistTracks)
      if (!tracks) return
      if (!tracks.length) {
        $q.notify({ type: 'warning', message: t('audioPlayer.unavailable') })
        return
      }
      const index = selected ? tracks.findIndex((track) => track.guid === selected.guid) : 0
      if (once) return await player.play(tracks[index], [tracks[index]], 0, 0)
      await playTracks(tracks, index, 0, (device) =>
        $q.notify({ message: t('audioPlayer.sentToDevice', { device }), timeout: 2400 }),
      )
    } catch (error) {
      logger.warn('Music playback failed', error)
      $q.notify({ type: 'negative', message: t('audioPlayer.unavailable') })
    }
  }

  async function queueMusic(next, song) {
    try {
      const tracks =
        song && mediaItem.value.media_type === 'ALBUMS'
          ? [playerTrack(song, { artist: parentItem.value, album: mediaItem.value, getPosterUrl })]
          : await musicSelection(song, song ? [song] : undefined)
      if (!tracks || !canQueue.value) return
      if (!tracks.length) throw new Error('Empty music queue')
      player.addToQueue(tracks, next)
      $q.notify({
        message: t(next ? 'audioPlayer.queuedNext' : 'audioPlayer.queuedLast', {
          count: tracks.length,
        }),
        timeout: 1400,
      })
    } catch (error) {
      logger.warn('Could not enqueue music', error)
      $q.notify({ type: 'negative', message: t('audioPlayer.unavailable') })
    }
  }

  return {
    groupedTracks,
    offlineAlbum: () => musicSelection(null, undefined, true),
    albumLength,
    isMultiDisc,
    canQueue,
    activeSong,
    formatTrackDuration,
    playTrack,
    queueMusic,
  }
}
