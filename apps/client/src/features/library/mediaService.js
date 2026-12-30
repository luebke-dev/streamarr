import { api } from 'src/shared/api/client'
import { useMediaTypeMapping } from 'src/features/library/useMediaTypeMapping'
import { invalidateApiCache } from 'src/shared/api/responseCache'
import { getMediaItem, invalidateMediaCache } from 'src/features/library/mediaApi'

/** Resolve an explicit selection from search or an artist's discography. */
export async function resolveMediaSelection(item) {
  if (item?.guid) return item.guid
  if (item?.in_library && item.id) return item.id
  const key = ['openlibrary_id', 'igdb_id', 'musicbrainz_id', 'tmdb_id'].find(
    (field) => item?.[field],
  )
  if (!key) return null
  const type = useMediaTypeMapping().getImportMediaType(item)
  const payload = { media_type: type, [key]: item[key] }
  if (key === 'musicbrainz_id' && type === 'SONGS') {
    payload.album_mbid = item.album_mbid
    payload.release_mbid = item.release_mbid
  }
  // Artist resolution can include a rate-limited catalog lookup and a biography.
  const options = type === 'ARTISTS' ? { timeout: 30000 } : undefined
  const { data } = await api.post('/api/search/get-or-import', payload, options)
  return data.guid
}

export async function resolveMoviePart(parentGuid, tmdbId) {
  const { data } = await api.post(`/api/media/${parentGuid}/collection/${tmdbId}/resolve`)
  return data.guid
}

export async function getTrailerPlayback(guid, signal) {
  const { data } = await api.get(`/api/media/${guid}/trailers`, { signal })
  return data.playback
}

export async function playTrailer(guid, signal) {
  const { data } = await api.post(`/api/media/${guid}/trailers/play`, null, {
    signal,
    timeout: 60000,
  })
  return data
}

export async function searchMediaReleases(guid) {
  const response = await api.post(`/api/media/${guid}/releases/search`)
  return response.data
}

export async function downloadMediaRelease(guid, releaseGuid) {
  const response = await api.post(`/api/media/${guid}/releases/${releaseGuid}/download`)
  return response.data
}

export async function deleteMediaRelease(guid, releaseGuid) {
  const response = await api.delete(`/api/media/${guid}/releases/${releaseGuid}`)
  return response.data
}

export async function deleteAllMediaReleases(guid) {
  const response = await api.delete(`/api/media/${guid}/releases`)
  return response.data
}

export async function reprobeMediaFile(guid, fileGuid) {
  const response = await api.post(`/api/media/${guid}/files/${fileGuid}/reprobe`)
  return response.data
}

export async function reprobeAllMediaFiles(guid) {
  const response = await api.post(`/api/media/${guid}/files/reprobe-all`)
  return response.data
}

export async function deleteMediaFile(guid, fileGuid) {
  const response = await api.delete(`/api/media/${guid}/files/${fileGuid}`)
  return response.data
}

export async function searchSubtitles(guid, params) {
  const response = await api.get(`/api/media/${guid}/subtitles/search`, { params })
  return response.data
}

/**
 * The managed subtitles of one item (uploaded or URL-backed).
 *
 * Distinct from the *embedded* tracks inside the file: those come from the decoder, these from
 * the server's per-item subtitle list.
 */
export async function getItemSubtitles(guid) {
  const response = await api.get(`/api/media/${guid}/subtitles`)
  return response.data
}

/** The text of one managed subtitle, as SRT/VTT text. */
export async function getItemSubtitleContent(guid, subtitleId) {
  const response = await api.get(
    `/api/media/${guid}/subtitles/${encodeURIComponent(subtitleId)}/content`,
    {
      responseType: 'text',
      transformResponse: [(data) => data],
    },
  )
  return response.data
}

export async function downloadSubtitle(guid, payload) {
  const response = await api.post(`/api/media/${guid}/subtitles/download`, payload)
  return response.data
}

export async function searchLyrics(guid, params) {
  const response = await api.get(`/api/media/${guid}/lyrics/search`, { params })
  return response.data
}

export async function downloadLyrics(guid, payload) {
  const response = await api.post(`/api/media/${guid}/lyrics/download`, payload)
  return response.data
}

export async function searchArtwork(guid, params) {
  const response = await api.get(`/api/media/${guid}/images/remote`, { params })
  return response.data
}

export async function selectRemoteArtwork(guid, imageType, payload) {
  const response = await api.put(`/api/media/${guid}/images/${imageType}/remote`, payload)
  await invalidateMediaCache(guid)
  return response.data
}

export async function uploadArtwork(guid, imageType, payload) {
  const response = await api.post(`/api/media/${guid}/images/${imageType}/upload`, payload)
  await invalidateMediaCache(guid)
  return response.data
}

export async function getEditableMetadata(guid, language) {
  const { data } = await api.get(`/api/media/${guid}/metadata/manual`, {
    params: language ? { language } : {},
  })
  return data
}

export async function updateManualMetadata(guid, changes) {
  const { data } = await api.put(`/api/media/${guid}/metadata/manual`, changes)
  await invalidateMediaCache(guid)
  return data
}

export function setMediaAge(guid, age) {
  return updateManualMetadata(guid, { min_age: age })
}

export async function searchIGDBMatches(guid, query) {
  const { data } = await api.get(`/api/media/${guid}/metadata/identify/live`, {
    params: { provider: 'igdb', query },
  })
  return data.items
}

export async function identifyGame(guid, providerId) {
  await api.put(`/api/media/${guid}/metadata/identify`, {
    provider: 'igdb',
    provider_id: providerId,
  })
  await invalidateMediaCache(guid)
}

export async function refreshMetadata(guid) {
  const response = await api.post(`/api/media/${guid}/refresh-metadata`)
  await invalidateMediaCache(guid)
  return response.data
}

export async function reloadMediaItem(guid) {
  await invalidateApiCache((key) => key.split('|')[3] === `/api/media/${guid}`)
  return getMediaItem(guid, { load_files: false, load_releases: false })
}

export async function getMediaAvailability(guid, gamePlatform) {
  const params = gamePlatform ? { game_platform: gamePlatform } : undefined
  const response = await api.get(`/api/media/${guid}/availability`, { params })
  return response.data
}

export async function setMediaWatch(guid, enabled) {
  const response = await api.post(`/api/media/${guid}/watch`, { enabled })
  invalidateMediaCache(guid)
  return response.data
}

export async function getMediaDownloads(guid) {
  const response = await api.get(`/api/media/${guid}/downloads`)
  return response.data || []
}

export async function getMediaUserData(guid, { includeDescription = false } = {}) {
  const url = `/api/media/${guid}/user-data`
  const response = await api.get(includeDescription ? `${url}?include_description=true` : url)
  return response.data
}

export async function setMediaPlayed(guid, played) {
  const method = played ? 'delete' : 'post'
  const response = await api[method](`/api/media/${guid}/played`)
  return response.data
}

export async function getInstantMix(guid) {
  const response = await api.get(`/api/suggestions/instant-mix/${guid}`)
  return response.data
}
