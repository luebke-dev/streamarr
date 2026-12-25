import { computed, reactive, ref, watch } from 'vue'
import { useAudioPlayerStore } from 'src/features/music/audioPlayer'
import { useRemoteControlStore } from 'src/features/remote-control/remoteControl'
import { isMediaGuid } from 'src/shared/utils/posterUrls'
import { playerTrack } from 'src/features/music/musicTracks'
import { useDevicePlayback } from 'src/features/remote-control/useDevicePlayback'
import { getMediaItem } from 'src/features/library/mediaApi'
import { formatTime, getMediaImageUrl } from 'src/shared/composables/useMediaFormatters'

const audioTypes = new Set(['music', 'audio', 'song'])
const videoTypes = new Set(['movie', 'episode', 'video'])

function castSeconds(time) {
  if (!time || !/^\d+(:\d+){0,2}(\.\d+)?$/.test(time)) return 0
  return String(time)
    .split(':')
    .reduce((seconds, value) => seconds * 60 + Number(value), 0)
}

function asTrack(status) {
  const kind = status?.media_type?.toLowerCase()
  if (!status || ['game', 'games', 'game_stream'].includes(kind)) return null
  if (!status.media_guid && !status.media_title) return null
  return {
    guid: isMediaGuid(status.media_guid) ? status.media_guid : null,
    title: status.media_title,
    mediaType: audioTypes.has(kind) ? 'SONGS' : kind,
    video: videoTypes.has(kind),
  }
}

const metadata = (guid) =>
  getMediaItem(guid, {
    load_files: false,
    load_releases: false,
    load_external_ids: false,
  })

// Queue entries may only have a song ID. Resolve missing relationships via the
// existing metadata cache and ignore results for a previous device or track.
function useTrackDetails(source, target) {
  const details = ref(null)
  watch(
    [target, () => source.value?.guid],
    async ([device, guid], _, cleanup) => {
      details.value = null
      const base = source.value
      if (!isMediaGuid(guid) || base.bookGuid || base.deviceOnly) return
      if (!device && base.albumGuid && base.artistGuid && base.artist && base.albumTitle) return
      let current = true
      cleanup(() => {
        current = false
      })
      try {
        const item = device || !base.albumGuid ? await metadata(guid) : base
        if (!current || !item) return
        if (item.media_type === 'SONGS' || (!device && !item.media_type)) {
          const id = item.parent_guid || base.albumGuid
          const album = id ? await metadata(id) : null
          if (!current) return
          const artist = album?.parent_guid ? await metadata(album.parent_guid) : null
          if (!current) return
          const track = playerTrack(item, { album, artist })
          details.value = {
            title: track.title || base.title,
            artist: track.artist || base.artist,
            artistGuid: track.artistGuid || base.artistGuid,
            albumTitle: track.albumTitle || base.albumTitle,
            albumGuid: track.albumGuid || base.albumGuid,
            albumArt: base.albumArt || track.albumArt,
            mediaType: track.mediaType,
          }
        } else {
          details.value = {
            title: item.title || base.title,
            artist: item.show_title,
            mediaType: item.media_type,
            albumArt: getMediaImageUrl(item, { preferBackdrop: base.video, fallback: null }),
          }
        }
      } catch {
        // Playback, seeking and an existing title still work offline.
      }
    },
    { immediate: true },
  )
  return computed(() => (source.value ? { ...source.value, ...details.value } : null))
}

// The local store retains ownership of its audio element and OS media session.
// Selecting a receiver changes only the transport presented by the player.
export function useNowPlaying() {
  const local = useAudioPlayerStore()
  const remote = useRemoteControlStore()
  const { key, cast, online, volume, failed, supported, send, refresh } = useDevicePlayback(remote)
  const status = computed(() => remote.targetNowPlaying)
  const castState = computed(() => remote.targetCastStatus?.transport_state?.toUpperCase())
  const playing = computed(() =>
    cast.value
      ? ['PLAYING', 'BUFFERING', 'TRANSITIONING'].includes(castState.value)
      : !!status.value?.is_playing,
  )
  const remoteTrack = computed(() => (cast.value ? null : asTrack(status.value)))
  const ready = computed(() =>
    cast.value
      ? !!remote.targetCastStatus &&
        !['IDLE', 'STOPPED', 'NO_MEDIA_PRESENT'].includes(castState.value)
      : !!remoteTrack.value,
  )
  const time = computed(() =>
    cast.value
      ? castSeconds(remote.targetCastStatus?.position)
      : (status.value?.position_seconds ?? 0),
  )
  const duration = computed(() =>
    cast.value
      ? castSeconds(remote.targetCastStatus?.duration)
      : (status.value?.duration_seconds ?? 0),
  )
  const toggle = computed(() => (playing.value ? 'pause' : 'resume'))
  const can = (command) => ready.value && supported(command)
  async function navigate(step) {
    const command = step > 0 ? 'next' : 'previous'
    if (!can(command)) return false
    receiver.queueStep = step
    const sent = await send(command)
    if (!sent) receiver.queueStep = 1
    return sent
  }
  const receiver = reactive({
    queueStep: 1,
    isVisible: true,
    remote: true,
    currentTrack: remoteTrack,
    isPlaying: playing,
    isLoading: computed(
      () =>
        !ready.value &&
        !remote.targetSession &&
        !remote.targetCastStatus &&
        (remote.targetSessionLoading || remote.targetCastStatusLoading),
    ),
    duration,
    currentTime: time,
    formattedCurrentTime: computed(() => formatTime(time.value)),
    formattedDuration: computed(() => formatTime(duration.value)),
    volume: computed(() => volume.value ?? 0.5),
    canChangeVolume: computed(() => can('volume')),
    canMute: computed(() => can('mute')),
    canSeek: computed(() => can('seek')),
    canPlay: computed(() => can(toggle.value)),
    hasPrevious: computed(() => can('previous')),
    hasNext: computed(() => can('next')),
    canRewind: computed(() => remoteTrack.value?.video && can('skip_backward')),
    canForward: computed(() => remoteTrack.value?.video && can('skip_forward')),
    canStop: computed(() => can('stop')),
    canReceive: computed(
      () =>
        !!remoteTrack.value?.guid &&
        ['movie', 'episode', 'music', 'audio'].includes(status.value?.media_type) &&
        online.value,
    ),
    next: () => navigate(1),
    previous: () => navigate(-1),
    rewind: () => can('skip_backward') && send('skip_backward', { seconds: 10 }),
    forward: () => can('skip_forward') && send('skip_forward', { seconds: 10 }),
    togglePlay: () => can(toggle.value) && send(toggle.value),
    seek: (seconds) => can('seek') && send('seek', { position: seconds }),
    toggleMute: () => can('mute') && send('mute'),
    setVolume: async (level) => {
      if (can('volume') && (await send('volume', { level }))) volume.value = level
    },
    stop: () => can('stop') && send('stop'),
    close: () => remote.clearTargetDevice(),
  })
  // Only the next confirmed change uses the requested direction. A later
  // automatic advance on the receiver must always move forward.
  watch(
    [key, () => remoteTrack.value?.guid || remoteTrack.value?.title],
    () => {
      receiver.queueStep = 1
    },
    { flush: 'post' },
  )
  const player = computed(() => (key.value ? receiver : local))
  const source = computed(() => player.value.currentTrack || player.value.requestedTrack)
  const track = useTrackDetails(source, key)
  const song = computed(() => {
    if (!player.value.currentTrack || track.value?.bookGuid || track.value?.video) return null
    if (key.value && track.value?.mediaType !== 'SONGS') return null
    return track.value?.guid
  })
  const stateLabel = computed(() => {
    if (receiver.isLoading) return 'remoteControl.loadingSession'
    if (remote.targetSessionError || remote.targetCastStatusError || !online.value)
      return 'remoteControl.sessionUnavailable'
    if (!ready.value) return 'remoteControl.idle'
    return playing.value ? 'audioPlayer.nowPlaying' : 'common.pause'
  })

  return { local, remote, key, player, track, song, stateLabel, failed, refresh }
}
