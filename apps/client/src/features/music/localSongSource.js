import { localContentUrl, localPlaybackUrl } from 'src/platform/nativeOffline'
import { useOfflineStore } from '../downloads/offline'
import { checkDownloads, offlineItem, offlineScope } from '../downloads/offlineLibrary'
import { releaseAudioUrl } from './audioElements'

const types = {
  ogg: 'audio/ogg',
  opus: 'audio/ogg',
  mp3: 'audio/mpeg',
  m4a: 'audio/mp4',
  aac: 'audio/aac',
  flac: 'audio/flac',
  wav: 'audio/wav',
}

export async function localSongSource(guid) {
  const owner = offlineScope()
  const item = owner && offlineItem(guid)
  if (item?.type !== 'music' || !(await checkDownloads())) return null
  const current = () => owner === offlineScope() && offlineItem(guid)?.key === item.key
  if (!current()) return null
  const url = await localPlaybackUrl(item.key)
  if (!url || !current()) return null
  if (navigator.onLine) {
    try {
      const store = useOfflineStore()
      await store.fetchManifest()
      const entry = store.findManifestItem(guid, { forDownload: true })
      if (!entry || entry.file_guid !== item.fileGuid || !current()) return null
    } catch (error) {
      // The server can be unreachable despite Wi-Fi. An explicit denial wins.
      if (error.response && error.response.status < 500) return null
    }
  }
  if (!current()) return null
  const content = await localContentUrl(item.key, url, types[item.format])
  if (current()) return content
  releaseAudioUrl(content)
  return null
}
