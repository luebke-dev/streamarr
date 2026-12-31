import { ref } from 'vue'
import { overlayServeUrl } from 'src/shared/utils/posterUrls'
import { playbackTypeFor } from 'src/shared/composables/useMediaFormatters'
import { catalogEntry, offlineCover, saveOfflineCover } from 'src/shared/api/apiCacheStorage'
import { api } from 'src/shared/api/client'
import { accountPermissions } from 'src/shared/session/accountPermissions'
import { getRefreshToken, getConfiguredServerUrl } from 'src/platform/authStorage'
import { desktopOfflineOwner } from 'src/platform/desktop/desktopConnection'
import { isDesktopApp, isAndroidApp } from 'src/platform/runtime'

// Namespace local file handles only. Permissions and media access are granted by the server.
export function offlineScope() {
  if (isDesktopApp()) {
    const owner=desktopOfflineOwner()
    return owner ? 'streamarr:offline:'+getConfiguredServerUrl()+':desktop:'+owner : null
  }
  if (!isAndroidApp()) return null
  try {
    const payload = getRefreshToken().split('.')[1].replace(/-/g, '+').replace(/_/g, '/')
    const { sub, exp, type } = JSON.parse(atob(payload))
    if (type !== 'refresh' || !sub || !(exp * 1000 > Date.now())) return null
    return 'streamarr:offline:' + getConfiguredServerUrl() + ':' + sub
  } catch {
    return null
  }
}

// File membership and access can change independently of playback position.
export const downloadRevision = ref(0)

function read(scope) {
  try {
    return JSON.parse(localStorage.getItem(scope)) || {}
  } catch {
    return {}
  }
}

export function offlineItems() {
  const scope = offlineScope()
  if (!scope) return []
  const data = read(scope)
  if (!data.allowed) return []
  return Object.values(data.items || {}).filter(
    (item) =>
      !item.blocked && !item.removed && (!item.expires || Date.parse(item.expires) > Date.now()),
  )
}

export function offlineItem(guid) {
  return offlineItems().find((item) => item.guid === guid)
}

// A downloaded edition can outlive the current server copy. Store only its
// display hint and identifier, never the viewer's acceptance or server paths.
function fileWarning(entry) {
  const hint = entry.quality_warning
  if (!hint?.source_id || !['cam', 'low_quality'].includes(hint.kind)) return null
  return { source_id: hint.source_id, kind: hint.kind, download: false }
}

// Reconcile transfers completed after leaving the detail page and offline deletions.
// A file omitted from a fresh manifest may no longer be played with this account.
export async function refreshDownloads(store, files) {
  const scope = offlineScope()
  if (!scope || !navigator.onLine) return
  const manifest = await store.fetchManifest({ force: true })
  if (scope !== offlineScope() || !manifest.device_guid) return
  const data = read(scope)
  const updates = []
  const byId = new Map(manifest.items.map((entry) => [entry.media_guid, entry]))
  for (const item of Object.values(data.items || {})) {
    const remote = byId.get(item.guid)
    if (item.fileGuid && item.fileGuid === remote?.file_guid && 'quality_warning' in remote) {
      item.qualityWarning = fileWarning(remote)
    }
    item.blocked = !remote
    if (remote && item.removed) updates.push([item.guid, { status: 'removed' }])
    if (remote && !item.removed && remote.status !== 'ready' && files.has(item.key)) {
      const bytes = files.get(item.key)
      updates.push([
        item.guid,
        { status: 'ready', progress: 100, downloadedBytes: bytes, totalBytes: bytes },
      ])
    }
    if (remote?.expires_at) item.expires = remote.expires_at
  }
  localStorage.setItem(scope, JSON.stringify(data))
  downloadRevision.value++
  for (const [guid, fields] of updates) {
    if (scope !== offlineScope()) break
    await store.updateOfflineItem(guid, { ...fields, deviceGuid: manifest.device_guid })
  }
}

export async function checkDownloads() {
  const scope = offlineScope()
  if (!scope) return false
  if (navigator.onLine === false) return !!read(scope).allowed
  let allowed = false
  try {
    const { offline_download_limit: limit } = await accountPermissions()
    allowed = limit === null || (Number.isInteger(limit) && limit > 0)
  } catch (error) {
    if (!error.response || error.response.status >= 500)
      return scope === offlineScope() && !!read(scope).allowed
  }
  if (scope !== offlineScope()) return false
  const data = read(scope)
  if (data.allowed !== allowed) {
    localStorage.setItem(scope, JSON.stringify({ ...data, allowed }))
    downloadRevision.value++
  }
  return allowed
}

const isVideo = (type) => type === 'episode' || type === 'movie'

function videoPosition(seconds, duration, watchedAt, isCompleted = false) {
  return {
    progress_seconds: Math.max(0, Math.floor(Number(seconds) || 0)),
    duration_seconds: Math.max(0, Math.floor(Number(duration) || 0)),
    last_watched_at: watchedAt,
    is_completed: isCompleted,
  }
}

export function rememberDownload(guid, item, automatic = false, userData, track) {
  const scope = offlineScope()
  const data = scope && read(scope)
  if (!data?.allowed) throw new Error('Offline-Downloads nicht erlaubt.')
  const items = data.items || {}
  // Never persist signed URLs, request headers or filesystem paths.
  const previous = items[guid]?.fileGuid === item.file_guid ? items[guid] : null
  const key = items[guid]?.key || crypto.randomUUID()
  const type = playbackTypeFor(item.media_type, 'episode')
  let playback = previous?.playback
  if (
    isVideo(type) &&
    userData?.media_item_guid === guid &&
    (!playback || Date.parse(userData.last_played_at) > Date.parse(playback.last_watched_at))
  ) {
    playback = videoPosition(
      userData.playback_position_seconds,
      userData.duration_seconds || item.duration,
      userData.last_played_at,
      userData.is_played,
    )
  }
  items[guid] = {
    key,
    guid,
    automatic: !!automatic,
    fileGuid: item.file_guid,
    title: item.media_title,
    duration: item.duration,
    expires: item.expires_at,
    type,
    ...(isVideo(type) && { playback, qualityWarning: fileWarning(item) }),
    ...(type === 'music' && {
      playback,
      artist: track?.artist,
      albumTitle: track?.albumTitle,
      albumGuid: track?.albumGuid,
      artistGuid: track?.artistGuid,
      replayGain: item.replay_gain ?? track?.replayGain ?? previous?.replayGain,
      format: item.file_name?.split('.').pop().toLowerCase(),
    }),
    ...(type === 'book' && {
      reading: previous?.reading,
      format: item.file_name?.split('.').pop().toLowerCase(),
    }),
  }
  localStorage.setItem(scope, JSON.stringify({ ...data, items }))
  if (!track) void pinOfflineArtwork().catch(() => {})
  return key
}

export function forgetDownload(guid) {
  const scope = offlineScope()
  const data = scope && read(scope)
  if (!data?.items) return
  if (data.items[guid]?.key) void saveOfflineCover(data.items[guid].key, null, () => true)
  if (!navigator.onLine) data.items[guid] = { guid, removed: true }
  else delete data.items[guid]
  localStorage.setItem(scope, JSON.stringify(data))
  downloadRevision.value++
}

// A catalogue entry can supply labels, never a file handle or playback permission.
export async function downloadHierarchy(item, cache = new Map()) {
  const owner = offlineScope()
  const scope = owner && localStorage.getItem(owner + ':catalog')
  if (!scope) return {}
  const lookup = (guid) => {
    if (!cache.has(guid)) cache.set(guid, catalogEntry(scope, guid))
    return cache.get(guid)
  }
  const media = await lookup(item.guid)
  if (media?.guid !== item.guid) return {}
  const parent = media.parent_guid && (await lookup(media.parent_guid))
  const root = parent?.parent_guid && (await lookup(parent.parent_guid))
  return offlineScope() === owner ? { media, parent, root } : {}
}

export async function describeDownload(item) {
  if (item.type === 'music') {
    // Music artwork belongs to the album. Never give it TV season labels.
    return { ...item, artworkGuid: item.albumGuid || item.guid }
  }
  const { media, parent: season, root: show } = await downloadHierarchy(item)
  if (!media) return item
  const artwork = [show, season, media].find((row) => row?.poster_path)
  return {
    ...item,
    title: media.title || item.title,
    description: media.description,
    show_title: show?.title,
    season_number: season?.sequence_number,
    episode_number: media.sequence_number,
    artworkGuid: artwork?.guid,
    overlay: overlayServeUrl(artwork),
  }
}

export async function pinOfflineArtwork(signal) {
  const owner = offlineScope()
  if (!owner || !navigator.onLine) return
  for (const download of offlineItems()) {
    const current = () =>
      !signal?.aborted &&
      offlineScope() === owner &&
      offlineItem(download.guid)?.key === download.key
    if (!current()) return
    if (await offlineCover(download.key)) continue
    const item = await describeDownload(download)
    if (!current() || !item.artworkGuid) continue
    const original = '/api/media/' + encodeURIComponent(item.artworkGuid) + '/images/poster/proxy'
    // Keep the small original as a fallback for older servers and oversized overlays.
    for (const url of [item.overlay, original]) {
      if (!url || !current()) continue
      try {
        const { data } = await api.get(url, {
          params: url === original ? { max_width: 240 } : undefined,
          responseType: 'blob',
          signal,
        })
        if (data?.type?.startsWith('image/') && data.size <= 1024 * 1024) {
          await saveOfflineCover(item.key, data, current)
          break
        }
      } catch {
        // Artwork is optional. Playback is independent of provider availability.
      }
    }
  }
}


export function downloadPosition(item) {
  return item?.type === 'book' ? item.reading : item?.playback
}

export function rememberPosition(guid, key, position) {
  const scope = offlineScope()
  const item = offlineItem(guid)
  if (!scope || !key || item?.key !== key || !(item.type === 'book' || item.type === 'music' || isVideo(item.type)))
    return false
  const data = read(scope)
  data.items[guid][item.type === 'book' ? 'reading' : 'playback'] = position
  localStorage.setItem(scope, JSON.stringify(data))
  return true
}

export function rememberVideoProgress(guid, key, seconds, duration, pending = false) {
  if (
    !key || !Number.isFinite(seconds) || seconds < 0 ||
    !Number.isFinite(duration) || duration <= 0 || !isVideo(offlineItem(guid)?.type)
  ) return false
  const position = videoPosition(seconds, duration, new Date().toISOString())
  if (pending) position.pending = crypto.randomUUID()
  return rememberPosition(guid, key, position)
}
