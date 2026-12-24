import { getMediaImageUrl } from 'src/shared/composables/useMediaFormatters'

/** Server metadata and older cached rows use the same fields, sometimes as JSON. */
export function musicTags(track) {
  const raw = track?.extra_data
  if (typeof raw !== 'string') return raw || {}
  try {
    return JSON.parse(raw) || {}
  } catch {
    return {}
  }
}

/** Local albums take precedence. Keep distinct editions and namesakes separate. */
export function artistAlbums(artist, albums, canImport) {
  if (!canImport) return albums
  const groups = musicTags(artist).release_groups
  if (!Array.isArray(groups)) return albums
  const title = (album) => album.title?.trim().toLowerCase()
  const year = (album) => album.release_date?.slice(0, 4)
  const key = (item) =>
    item?.musicbrainz_id ||
    item?.spotify_id ||
    musicTags(item).musicbrainz_album ||
    musicTags(item).spotify_album
  const local = new Set(albums.map(key))
  const extra = groups.filter((group) => {
    const id = key(group)
    if (!id || !group.title || local.has(id)) return false
    local.add(id)
    return !albums.some(
      (album) =>
        title(album) === title(group) &&
        (!year(album) || !year(group) || year(album) === year(group)),
    )
  })
  return albums.concat(extra)
}

function position(number) {
  const value = Number(number)
  return Number.isSafeInteger(value) && value > 0 ? value : null
}

export function groupAlbumTracks(items) {
  const groups = new Map()
  for (const track of items) {
    const discNumber = position(musicTags(track).disc_number) || 1
    if (!groups.has(discNumber)) groups.set(discNumber, { discNumber, tracks: [] })
    groups.get(discNumber).tracks.push(track)
  }
  for (const { tracks } of groups.values()) {
    // Preserve the server order for alternative versions at the same position.
    tracks.sort(
      (a, b) =>
        (position(a.sequence_number) ?? Infinity) - (position(b.sequence_number) ?? Infinity),
    )
  }
  return [...groups.values()].sort((a, b) => a.discNumber - b.discNumber)
}

export function trackSeconds(track) {
  const seconds =
    Number(musicTags(track).duration_ms) / 1000 ||
    Number(track.duration_seconds || track.files?.[0]?.duration || track.duration || track.runtime)
  return Number.isFinite(seconds) && seconds > 0 ? seconds : 0
}

export function musicPerformer(track, tags = musicTags(track)) {
  return tags.artist || track.artist || track.description || tags.album_artist || ''
}

export function playerTrack(track, { album, artist, getPosterUrl } = {}) {
  const tags = musicTags(track)
  const performer = musicPerformer(track, tags) || artist?.title || ''
  const artistName = artist?.title || tags.album_artist
  const poster =
    getPosterUrl ||
    ((value) => getMediaImageUrl(value, { preferBackdrop: false, fallback: null, width: 'w780' }))
  const art = poster(track) || (album && poster(album))
  return {
    guid: track.guid || track.media_item_guid,
    title: track.title,
    artist: performer,
    // Compilation album artists are not necessarily the performing artist.
    artistGuid:
      track.artistGuid || (artistName === performer ? artist?.guid || album?.parent_guid : null),
    mediaType: track.media_type || track.mediaType || 'SONGS',
    albumTitle: album?.title || tags.album || track.albumTitle || track.album_title || '',
    albumGuid: track.parent_guid || track.albumGuid || album?.guid || null,
    albumArt: art || track.albumArt || null,
    playlistTitle: track.playlistTitle,
    playlistGuid: track.playlistGuid,
    duration: trackSeconds(track),
  }
}

export function localSong(track) {
  return Boolean(track?.files?.length) || track?.availability_status === 'available'
}

/** Do not acquire an entire partial collection when the user presses Listen. */
export function listeningQueue(tracks, selected) {
  const available = tracks.filter(localSong)
  if (selected && !localSong(selected)) return [selected]
  return available.length ? available : tracks.slice(0, 1)
}

export const MAX_REMOTE_TRACKS = 500

export function remoteMusicQueue(tracks, index) {
  if (!Number.isInteger(index) || !tracks[index]) return null
  const offset = Math.max(0, Math.min(index, tracks.length - MAX_REMOTE_TRACKS))
  return {
    ids: tracks.slice(offset, offset + MAX_REMOTE_TRACKS).map((t) => t.guid),
    index: index - offset,
  }
}
