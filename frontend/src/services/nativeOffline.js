import { getServerUrl, getAccessToken } from 'src/utils/authStorage'

/**
 * Offline copies on an Android device: the interface's side of `DownloadStore.kt`.
 *
 * The server already owns the state machine (`/api/devices/{guid}/offline-items` with
 * `queued → downloading → ready`), and the web build already downloads through the manifest's
 * signed URLs (`src/stores/offline.js`). This module adds only what a browser cannot do: put
 * the bytes into app storage and play them back without a network.
 *
 * Deliberately not a store: it holds no state that the server or the disk also holds. The
 * plugin is the truth about "what is on this device", the server is the truth about "what
 * should be", and a third copy in a Pinia store would be the one that goes stale.
 */

/** The plugin proxy, or `null` outside a Capacitor shell. Same access path as the player. */
function nativePlugin() {
  if (typeof window === 'undefined') return null
  return window.Capacitor?.Plugins?.StreamarrPlayer ?? null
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
export async function startNativeDownload({ mediaGuid, url, headers } = {}) {
  const plugin = nativePlugin()
  if (!plugin) throw new Error('Kein natives Plugin: Download nur in der Android-App.')
  if (!mediaGuid || !url) throw new Error('Download braucht mediaGuid und url.')

  const server = getServerUrl()
  const target = new URL(url, server || undefined)
  if (!['http:', 'https:'].includes(target.protocol)) throw new Error('Ungültige Download-Adresse.')
  // The manifest normally contains an authenticated, server-relative media URL.
  // Never send the account token to an external signed URL.
  const sameServer = server && target.origin === new URL(server).origin
  const token = sameServer && getAccessToken()
  await plugin.download({
    mediaGuid,
    url: target.href,
    headers: token ? { ...headers, Authorization: 'Bearer ' + token } : undefined,
  })
  return { mediaGuid }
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
  return path.startsWith('file://') ? path : `file://${path}`
}

/**
 * Subscribes to the plugin's download events.
 *
 * Returns an async unsubscribe, like the player adapter, so a component can hand it straight to
 * `onUnmounted` without knowing how Capacitor's listener handles work.
 */
export function onNativeDownloadEvent(handler) {
  const plugin = nativePlugin()
  if (!plugin || typeof handler !== 'function') return async () => {}

  const handles = ['download:progress', 'download:done', 'download:error'].map((eventName) =>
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
