import { loadMediaChildren, loadMediaItem } from 'src/services/mediaService'
import { groupAlbumTracks, listeningQueue, playerTrack } from 'src/utils/musicTracks'
import { playRemoteMusicQueue } from 'src/composables/useMediaCastPlayback'
import { useAudioPlayerStore } from 'src/stores/audioPlayer'
import { useRemoteControlStore } from 'src/stores/remoteControl'

/**
 * Resolve an artist, release or song into the same queue on every page.
 * Detail views can pass the relationships they have already loaded.
 */
export async function resolveMusicSelection(
  item,
  { selected, children, albumDiscs, parent, grandparent, getPosterUrl } = {},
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
    songs = await loadMediaChildren(item.guid, true, undefined, { tracksOnly: true })
  } else {
    const discs = albumDiscs || groupAlbumTracks(children || (await loadMediaChildren(item.guid)))
    songs = discs.flatMap((disc) => disc.tracks)
  }
  const byId = new Map(albums.map((album) => [album.guid, album]))
  return listeningQueue(
    songs.filter((song) => song.media_type === 'SONGS'),
    selected,
  ).map((song) => playerTrack(song, { album: byId.get(song.parent_guid), artist, getPosterUrl }))
}

export async function playTracks(tracks, index = 0, seconds = 0) {
  if (!tracks?.[index]) return false
  const remote = useRemoteControlStore()
  if (remote.hasRemoteTarget) {
    if (!(await playRemoteMusicQueue(remote, tracks, index, seconds)))
      throw new Error('Remote playback failed')
  } else {
    await useAudioPlayerStore().play(tracks[index], tracks, seconds, index)
  }
  return true
}

let selection = 0
export async function playLibraryMusic(summary, { resumeAt, current = () => true } = {}) {
  const request = ++selection
  const player = useAudioPlayerStore()
  const playback = player._loadId
  const item = await loadMediaItem(summary.guid, { load_releases: false, load_external_ids: false })
  let tracks = await resolveMusicSelection(item)
  let index = 0
  if (resumeAt != null && item.media_type === 'SONGS' && item.parent_guid) {
    // Restore the album queue if the selected song still belongs to it.
    const songs = await loadMediaChildren(item.parent_guid)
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
  return playTracks(tracks, index, Number.isFinite(resumeAt) && resumeAt > 0 ? resumeAt : 0)
}
