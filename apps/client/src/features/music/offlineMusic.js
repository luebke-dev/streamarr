import { effectScope, reactive, watch } from 'vue'
import {
  checkDownloads,
  offlineItems,
  offlineScope,
  pinOfflineArtwork,
} from '../downloads/offlineLibrary'
import { useOfflineDownload } from '../downloads/useOfflineDownload'
import { useOfflineStore } from '../downloads/offline'
import { listNativeDownloads } from 'src/platform/nativeOffline'

// The device manifest owns authorization. A grouping stores only the display
// name and ordered song IDs (including intentional duplicates), never URLs.
function readGroups(owner) {
  try {
    const groups = owner && JSON.parse(localStorage.getItem(owner + ':music-groups'))
    if (Array.isArray(groups)) return groups.filter((group) => Array.isArray(group?.ids))
  } catch {
    // Older copies can still be opened as individual tracks.
  }
  return []
}

export function offlineMusicGroups(items, owner = offlineScope()) {
  const songs = new Map(
    items.filter((item) => item.type === 'music').map((song) => [song.guid, song]),
  )
  const used = new Set()
  const groups = []
  for (const { id, title, kind, ids } of readGroups(owner)) {
    const tracks = ids.map((guid) => songs.get(guid)).filter(Boolean)
    if (!tracks.length) continue
    for (const track of tracks) used.add(track.guid)
    groups.push({ id, title, kind, tracks })
  }
  const singles = [...songs.values()].filter((song) => !used.has(song.guid))
  if (singles.length) groups.push({ id: 'singles', kind: 'songs', tracks: singles })
  return groups
}

async function storedSongs() {
  const keys = new Set((await listNativeDownloads()).map((file) => file.mediaGuid))
  return new Set(
    offlineItems()
      .filter((item) => item.type === 'music' && keys.has(item.key))
      .map((item) => item.guid),
  )
}

export async function savedMusicGroup(id) {
  const owner = offlineScope()
  const group = owner && readGroups(owner).find((row) => row.id === id)
  if (!group?.ids.length) return false
  const files = await storedSongs()
  return owner === offlineScope() && group.ids.every((guid) => files.has(guid))
}

export function localQueue(group) {
  return group.tracks.map((item) => ({
    guid: item.guid,
    title: item.title,
    artist: item.artist,
    albumTitle: item.albumTitle,
    albumGuid: item.albumGuid,
    artistGuid: item.artistGuid,
    duration: item.duration,
    replayGain: item.replayGain,
    albumArt: item.blob,
    mediaType: 'SONGS',
    ...(group.kind === 'playlist' && { playlistTitle: group.title, playlistGuid: group.id }),
    localOnly: true,
    deviceOnly: true,
  }))
}

// Detached from the detail route, but scoped to the logged-in owner. Moving
// to the mini player must not strand the rest of the album.
export const musicTransfer = reactive({
  owner: null,
  id: null,
  done: 0,
  total: 0,
  failed: 0,
  percent: 0,
  stopping: false,
})

function startTrack(owner, track, entry) {
  const scope = effectScope(true)
  return new Promise((resolve) => {
    let watchdog
    const guard = setInterval(() => {
      if (owner !== offlineScope()) finish(false)
    }, 2000)
    function finish(success) {
      clearInterval(guard)
      clearTimeout(watchdog)
      scope.stop()
      resolve(success)
    }
    scope.run(() => {
      const transfer = useOfflineDownload(track.guid, { prepared: { scope: owner, entry, track } })
      watch([transfer.status, transfer.progress], ([status, progress]) => {
        if (owner !== offlineScope() || status === 'failed') return finish(false)
        if (status === 'ready') return finish(true)
        musicTransfer.percent = progress
        clearTimeout(watchdog)
        watchdog = setTimeout(() => finish(false), 180000)
      })
      void transfer
        .start()
        .then(() => {
          if (owner !== offlineScope()) finish(false)
        })
        .catch(() => finish(false))
    })
  })
}

export async function saveMusicGroup({ id, title, kind, tracks }) {
  const scope = offlineScope()
  if (!scope || !id || musicTransfer.id || !tracks.length) return
  const store = useOfflineStore()
  const unique = new Map(tracks.map((track) => [track.guid, track]))
  Object.assign(musicTransfer, {
    owner: scope,
    id,
    done: 0,
    total: unique.size,
    failed: 0,
    percent: 0,
    stopping: false,
  })
  const current = () => offlineScope() === scope && navigator.onLine !== false
  try {
    if (!current() || !(await checkDownloads()) || !current())
      throw new Error('Offline copies not allowed')
    const saved = await storedSongs()
    if (!current()) return
    const pending = [...unique.keys()].filter((guid) => !saved.has(guid))
    musicTransfer.done = unique.size - pending.length
    const rememberGroup = () => {
      const groups = readGroups(scope).filter((group) => group.id !== id)
      groups.unshift({ id, title, kind, ids: tracks.map((track) => track.guid) })
      localStorage.setItem(scope + ':music-groups', JSON.stringify(groups))
    }
    if (!pending.length) rememberGroup()
    // The existing sync API accepts up to 100 unique IDs per request.
    for (
      let offset = 0;
      offset < pending.length && current() && !musicTransfer.stopping;
      offset += 100
    ) {
      const ids = pending.slice(offset, offset + 100)
      await store.requestOfflineSync(ids)
      if (!current()) break
      await store.fetchManifest({ force: true })
      if (!current()) break
      const entries = ids.map((guid) => store.findManifestItem(guid, { forDownload: true }))
      // Retain order on interruption, but only after the server granted the request.
      if (offset === 0) rememberGroup()
      for (const [i, guid] of ids.entries()) {
        if (!current()) break
        const entry = entries[i]
        if (musicTransfer.stopping || !entry?.download_url || entry.media_type !== 'SONGS') {
          await store
            .updateOfflineItem(guid, { status: musicTransfer.stopping ? 'removed' : 'failed' })
            .catch(() => {})
          if (!musicTransfer.stopping) musicTransfer.failed++
          continue
        }
        musicTransfer.percent = 0
        if (await startTrack(scope, unique.get(guid), entry)) musicTransfer.done++
        else musicTransfer.failed++
      }
    }
    if (!current()) return
    void pinOfflineArtwork().catch(() => {})
    return {
      done: musicTransfer.done,
      total: musicTransfer.total,
      failed: musicTransfer.failed,
      stopped: musicTransfer.stopping,
    }
  } finally {
    musicTransfer.id = musicTransfer.owner = null
  }
}
