import { nativePlugin as androidPlayer } from './android/plugin'
import { isDesktopApp } from 'src/platform/runtime'
import { invoke } from '@tauri-apps/api/core'
import { listen } from '@tauri-apps/api/event'
import { getServerUrl, getAccessToken } from 'src/platform/authStorage'

/**
 * Offline copies on an Android device: the interface's side of `DownloadStore.kt`.
 *
 * The server already owns the state machine (`/api/devices/{guid}/offline-items` with
 * `queued → downloading → ready`), and the web build already downloads through the manifest's
 * signed URLs (`src/features/downloads/offline.js`). This module adds only what a browser cannot do: put
 * the bytes into app storage and play them back without a network.
 *
 * Deliberately not a store: it holds no state that the server or the disk also holds. The
 * plugin is the truth about "what is on this device", the server is the truth about "what
 * should be", and a third copy in a Pinia store would be the one that goes stale.
 */

/** The plugin proxy, or `null` outside a Capacitor shell. Same access path as the player. */
const desktop = {
  async download({ mediaGuid: key, url }) {
    const path = new URL(url).pathname
    const match = /^\/api\/media\/([a-f0-9-]+)\/files\/([a-f0-9-]+)\/download$/i.exec(path)
    if (!match) throw new Error('Ungültiger Download')
    await invoke('offline_download', { key, media: match[1], source: match[2] })
  },
  downloads: () => invoke('offline_files'),
  deleteDownload: async ({ mediaGuid: key }) => ({
    deleted: await invoke('offline_delete', { key }),
  }),
  async localFile({ mediaGuid }) {
    const found = (await this.downloads()).items.some((item) => item.mediaGuid === mediaGuid)
    return found ? { path: 'streamarr-offline:' + mediaGuid } : null
  },
  async addListener(name, callback) {
    return { remove: await listen(name, (event) => callback(event.payload)) }
  },
}
function nativePlugin() {
  if (typeof window === 'undefined') return null
  if (isDesktopApp()) return desktop
  return androidPlayer()
}

/** Whether this client can keep a film on the device at all. */
export function canDownloadNatively() {
  return nativePlugin() !== null
}

/**
 * Starts a download and resolves as soon as it begins.
 *
 * Use the manifest's download_url, independent of any playback session.
 * Progress arrives as `download:progress` events — a promise that resolved at the end would
 * leave a 40-minute download with no feedback.
 */
export async function startNativeDownload({ mediaGuid, url, headers, wifiOnly, limitGB } = {}) {
  const plugin = nativePlugin()
  if (!plugin) throw new Error('Kein natives Plugin: Download nur in der Android-App.')
  if (!mediaGuid || !url) throw new Error('Download braucht mediaGuid und url.')

  const server = getServerUrl()
  const target = new URL(url, server || undefined)
  if (target.protocol !== 'https:') throw new Error('Ungültige Download-Adresse.')
  // The manifest normally contains an authenticated, server-relative media URL.
  // Never send the account token to an external signed URL.
  const sameServer = server && target.origin === new URL(server).origin
  const token = sameServer && getAccessToken()
  await plugin.download({
    mediaGuid,
    url: target.href,
    ...(wifiOnly ? { wifiOnly: true, limitGB } : {}),
    headers: token ? { ...headers, Authorization: 'Bearer ' + token } : undefined,
  })
  return { mediaGuid }
}

export async function canPrefetch() {
  const plugin = nativePlugin()
  return !!(await plugin?.prefetchAvailable?.())?.available
}

/** What the device currently holds. */
export async function listNativeDownloads() {
  const plugin = nativePlugin()
  if (!plugin) return []
  const result = await plugin.downloads()
  return result?.items ?? []
}

/** Removes one item from the device; returns whether something was deleted. */
export async function removeNativeDownload(mediaGuid) {
  const plugin = nativePlugin()
  if (!plugin) return false
  const result = await plugin.deleteDownload({ mediaGuid })
  return Boolean(result?.deleted)
}

/**
 * A `file://` URL for a downloaded item, or `null`.
 *
 * Returned as a URL rather than a path because that is what the player takes, and because the
 * scheme is what makes `DefaultDataSource` pick the local reader instead of HTTP.
 */
export async function localPlaybackUrl(mediaGuid) {
  const plugin = nativePlugin()
  if (!plugin || !mediaGuid) return null
  const result = await plugin.localFile({ mediaGuid })
  const path = result?.path
  if (!path) return null
  if (plugin === desktop) return path
  return path.startsWith('file://') ? path : `file://${path}`
}

/**
 * Subscribes to the plugin's download events.
 *
 * Returns an async unsubscribe, like the player adapter, so a component can hand it straight to
 * `onUnmounted` without knowing how Capacitor's listener handles work.
 */
export function onNativeDownloadEvent(
  handler,
  events = ['download:progress', 'download:done', 'download:error'],
) {
  const plugin = nativePlugin()
  if (!plugin || typeof handler !== 'function') return async () => {}

  const handles = events.map((eventName) =>
    plugin.addListener(eventName, (payload) => handler(eventName, payload)),
  )

  return async () => {
    for (const pending of handles) {
      try {
        const handle = await pending
        await handle?.remove?.()
      } catch {
        // Removing a listener the bridge already dropped is not an error worth reporting.
      }
    }
  }
}

export async function localContentUrl(key, localUrl, type = '') {
  if (!isDesktopApp()) return window.Capacitor?.convertFileSrc(localUrl)
  const data = await invoke('offline_content', { key })
  return URL.createObjectURL(new Blob([data], { type }))
}
