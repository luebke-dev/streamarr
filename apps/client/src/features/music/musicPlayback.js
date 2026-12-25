import { getMediaItemChildren, getMediaItem } from 'src/features/library/mediaApi'
import {
  groupAlbumTracks,
  listeningQueue,
  localSong,
  playerTrack,
} from 'src/features/music/musicTracks'
import { playRemoteMusicQueue } from 'src/features/remote-control/useMediaCastPlayback'
import { useAudioPlayerStore } from 'src/features/music/audioPlayer'
import { useRemoteControlStore } from 'src/features/remote-control/remoteControl'
import { Dialog } from 'quasar'
import { savedMusicQueue } from './listening'

export async function openMusicMix(mode, seed) {
  const { default: component } = await import('./MusicMixDialog.vue')
  return Dialog.create({ component, componentProps: { mode, seed } })
}

export function musicDeviceName(target) {
  return target?.name || target?.browser || target?.platform || 'Streamarr'
}

async function chooseTarget(remote, target) {
  const session = await remote.loadTargetSession(target)
  if (remote.targetDevice?.device_id !== target.device_id) return null
  const now = session?.now_playing || remote.targetNowPlaying
  const type = now?.media_type || session?.device?.current_media_type
  if (session && (!type || ['audio', 'music'].includes(type))) return 'remote'
  const canReplace = !!now?.media_guid && ['episode', 'movie', 'video'].includes(type)
  const { default: component } = await import('src/features/music/MusicTargetDialog.vue')
  const answer = await new Promise((resolve) => {
    Dialog.create({
      component,
      componentProps: {
        device: musicDeviceName(target),
        title: now?.media_title || session?.device?.current_media_title,
        canReplace,
      },
    })
      .onOk(resolve)
      .onDismiss(() => resolve(null))
  })
  if (remote.targetDevice?.device_id !== target.device_id) return null
  if (answer === 'local') return 'local'
  return answer === 'remote' && canReplace ? now.media_guid : null
}

/**
 * Resolve an artist, release or song into the same queue on every page.
 * Detail views can pass the relationships they have already loaded.
 */
export async function resolveMusicSelection(
  item,
  {
    selected,
    children,
    albumDiscs,
    parent,
    grandparent,
    getPosterUrl,
    artistTracks,
    localOnly = false,
  } = {},
) {
  if (item.media_type === 'SONGS') {
    return [playerTrack(item, { album: parent, artist: grandparent, getPosterUrl })]
  }
  const artistPage = item.media_type === 'ARTISTS'
  if (!artistPage && item.media_type !== 'ALBUMS') return []
  const artist = artistPage ? item : parent
  const albums = artistPage ? children || [] : [item]
  let songs
  if (artistPage) {
    songs =
      artistTracks ?? (await getMediaItemChildren(item.guid, true, undefined, { tracksOnly: true }))
  } else {
    const discs =
      albumDiscs || groupAlbumTracks(children || (await getMediaItemChildren(item.guid)))
    songs = discs.flatMap((disc) => disc.tracks)
  }
  const byId = new Map(albums.map((album) => [album.guid, album]))
  const entries = songs.filter((song) => song.media_type === 'SONGS')
  const queue = localOnly ? entries.filter(localSong) : listeningQueue(entries, selected)
  const tracks = queue.map((song) =>
    playerTrack(song, { album: byId.get(song.parent_guid), artist, getPosterUrl }),
  )
  if (!artistPage && !selected && queue.length === 1 && !localSong(queue[0])) {
    tracks[0].refreshAlbum = item.guid
  }
  return tracks
}

export async function playTracks(tracks, index = 0, seconds = 0, onSent, options) {
  if (!tracks?.[index]) return false
  const settings = options ? [options] : []
  const remote = useRemoteControlStore()
  const target = remote.targetDevice
  let replacement
  if (target && !remote.isNativeCastTarget(target)) {
    const choice = await chooseTarget(remote, target)
    if (!choice) return true
    if (choice === 'local') remote.clearTargetDevice()
    else if (choice !== 'remote') replacement = choice
  }
  if (remote.hasRemoteTarget) {
    if (!(await playRemoteMusicQueue(remote, tracks, index, seconds, replacement, ...settings)))
      throw new Error('Remote playback failed')
    onSent?.(musicDeviceName(target))
  } else {
    await useAudioPlayerStore().play(tracks[index], tracks, seconds, index, ...settings)
  }
  return true
}

let selection = 0
export async function playLibraryMusic(summary, { resumeAt, current = () => true } = {}) {
  const request = ++selection
  const player = useAudioPlayerStore()
  const playback = player._loadId
  const item = await getMediaItem(summary.guid, { load_releases: false, load_external_ids: false })
  const resumeSong = resumeAt != null && item.media_type === 'SONGS'
  const saved = resumeSong ? await savedMusicQueue(item.guid) : null
  let tracks = saved?.tracks ?? (await resolveMusicSelection(item))
  let index = saved?.index ?? 0
  if (!saved && resumeSong && item.parent_guid) {
    // Restore the album queue if the selected song still belongs to it.
    const songs = await getMediaItemChildren(item.parent_guid)
    const ordered = groupAlbumTracks(songs).flatMap((disc) => disc.tracks)
    const queue = listeningQueue(ordered, item)
    const position = queue.findIndex((track) => track.guid === item.guid)
    if (position >= 0) {
      tracks = queue.map((track) => playerTrack(track))
      index = position
    }
  }
  // A later click takes precedence over a delayed album response.
  if (request !== selection || playback !== player._loadId || !current()) return true
  return playTracks(
    tracks,
    index,
    Number.isFinite(resumeAt) && resumeAt > 0 ? resumeAt : 0,
    undefined,
    saved?.options,
  )
}
