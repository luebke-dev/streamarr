/**
 * The offline layer's edge towards the plugin.
 *
 * Nothing here downloads anything: the plugin and the disk do. What is tested is the glue that
 * *can* be wrong without anyone noticing — the `file://` prefix, the empty-list fallback, and
 * the promise the player expects. Those are the parts that would otherwise only fail on a
 * phone, in airplane mode, at the one moment the feature is supposed to work.
 */

import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'

import {
  canDownloadNatively,
  startNativeDownload,
  listNativeDownloads,
  removeNativeDownload,
  localPlaybackUrl,
  onNativeDownloadEvent,
} from 'src/platform/nativeOffline'

vi.mock('src/platform/authStorage', () => ({
  getServerUrl: () => 'https://server.example',
  getAccessToken: () => 'test-only',
}))

function installPlugin(overrides = {}) {
  const plugin = {
    download: vi.fn(async () => ({ started: true })),
    downloads: vi.fn(async () => ({ items: [] })),
    deleteDownload: vi.fn(async () => ({ deleted: true })),
    localFile: vi.fn(async () => ({ path: null })),
    addListener: vi.fn(async () => ({ remove: vi.fn(async () => {}) })),
    ...overrides,
  }
  vi.stubGlobal('window', { Capacitor: { Plugins: { StreamarrPlayer: plugin } } })
  return plugin
}

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('nativeOffline', () => {
  describe('outside a Capacitor shell', () => {
    beforeEach(() => {
      vi.stubGlobal('window', {})
    })

    it('reports that nothing can be downloaded', () => {
      expect(canDownloadNatively()).toBe(false)
    })

    it('refuses to start a download instead of pretending', async () => {
      await expect(startNativeDownload({ mediaGuid: 'a', url: 'https://x/y' })).rejects.toThrow(
        /Android-App/,
      )
    })

    it('returns an empty list rather than throwing', async () => {
      expect(await listNativeDownloads()).toEqual([])
      expect(await removeNativeDownload('a')).toBe(false)
      expect(await localPlaybackUrl('a')).toBe(null)
    })

    it('hands back a no-op unsubscribe', async () => {
      const unsubscribe = onNativeDownloadEvent(() => {})
      await expect(unsubscribe()).resolves.toBeUndefined()
    })
  })

  describe('inside the app', () => {
    it('resolves authenticated backend downloads on the configured server', async () => {
      const plugin = installPlugin()
      await startNativeDownload({ mediaGuid: 'a', url: '/api/media/a/files/b/download' })
      expect(plugin.download).toHaveBeenCalledWith({
        mediaGuid: 'a',
        url: 'https://server.example/api/media/a/files/b/download',
        headers: { Authorization: 'Bearer test-only' },
      })
    })

    it('passes the guid and the manifest URL through unchanged', async () => {
      const plugin = installPlugin()
      await startNativeDownload({ mediaGuid: 'abc', url: 'https://s/x.mkv?sig=1' })
      expect(plugin.download).toHaveBeenCalledWith({
        mediaGuid: 'abc',
        url: 'https://s/x.mkv?sig=1',
        headers: undefined,
      })
    })

    it('rejects an incomplete request before reaching the plugin', async () => {
      const plugin = installPlugin()
      await expect(startNativeDownload({ mediaGuid: 'abc' })).rejects.toThrow(/mediaGuid und url/)
      expect(plugin.download).not.toHaveBeenCalled()
    })

    it('adds the file scheme exactly once', async () => {
      installPlugin({
        localFile: vi.fn(async () => ({ path: '/data/user/0/app/files/offline/a.mkv' })),
      })
      expect(await localPlaybackUrl('a')).toBe('file:///data/user/0/app/files/offline/a.mkv')

      installPlugin({
        localFile: vi.fn(async () => ({ path: 'file:///data/user/0/app/files/offline/a.mkv' })),
      })
      expect(await localPlaybackUrl('a')).toBe('file:///data/user/0/app/files/offline/a.mkv')
    })

    it('treats a missing path as "not downloaded"', async () => {
      installPlugin({ localFile: vi.fn(async () => ({ path: null })) })
      expect(await localPlaybackUrl('a')).toBe(null)
    })

    it('lists what the plugin reports and tolerates a bare response', async () => {
      installPlugin({
        downloads: vi.fn(async () => ({ items: [{ mediaGuid: 'a', path: '/p', bytes: 3 }] })),
      })
      expect(await listNativeDownloads()).toEqual([{ mediaGuid: 'a', path: '/p', bytes: 3 }])

      installPlugin({ downloads: vi.fn(async () => undefined) })
      expect(await listNativeDownloads()).toEqual([])
    })

    it('subscribes to all three download events and unsubscribes them', async () => {
      const remove = vi.fn(async () => {})
      const plugin = installPlugin({ addListener: vi.fn(async () => ({ remove })) })

      const handler = vi.fn()
      const unsubscribe = onNativeDownloadEvent(handler)
      await unsubscribe()

      const subscribed = plugin.addListener.mock.calls.map(([name]) => name)
      expect(subscribed).toEqual(['download:progress', 'download:done', 'download:error'])
      // Three listeners, three removals — a leaked listener survives the component.
      expect(remove).toHaveBeenCalledTimes(3)
      expect(handler).not.toHaveBeenCalled()
    })

    it('delivers event payloads with their event name', async () => {
      const plugin = installPlugin()
      const handler = vi.fn()
      onNativeDownloadEvent(handler)

      // Invoke the listener the plugin was given for progress.
      const call = plugin.addListener.mock.calls.find(([name]) => name === 'download:progress')
      call[1]({ mediaGuid: 'a', downloaded: 10, total: 100 })

      expect(handler).toHaveBeenCalledWith('download:progress', {
        mediaGuid: 'a',
        downloaded: 10,
        total: 100,
      })
    })
  })
})
