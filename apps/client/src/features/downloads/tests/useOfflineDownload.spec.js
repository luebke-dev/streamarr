/**
 * The download's order of operations.
 *
 * The composable's whole job is sequence: tell the server "queued", wait for a signed URL, hand
 * the URL to the plugin, mirror the progress back. Each of those can fail on its own, and the
 * tests below pin the two that are easy to get wrong and impossible to see in a browser:
 * reporting a status that the file does not back up, and leaving a listener attached after the
 * component is gone.
 */

import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { ref, effectScope } from 'vue'

const storeMock = {
  requestOfflineSync: vi.fn(async () => ({})),
  fetchManifest: vi.fn(async () => ({})),
  findManifestItem: vi.fn(() => null),
  updateOfflineItem: vi.fn(async () => ({})),
}

const nativeMock = {
  canPrefetch: vi.fn(async () => true),
  localPlaybackUrl: vi.fn(async () => null),
  canDownloadNatively: vi.fn(() => true),
  startNativeDownload: vi.fn(async () => ({})),
  removeNativeDownload: vi.fn(async () => true),
  onNativeDownloadEvent: vi.fn(() => () => {}),
}

vi.mock('src/features/downloads/offline', () => ({ useOfflineStore: () => storeMock }))
vi.mock('src/platform/nativeOffline', () => nativeMock)

const permit = vi.fn(async () => true)
vi.mock('src/features/downloads/offlineLibrary', () => ({
  offlineScope: () => 'user',
  checkDownloads: permit,
  offlineItem: key => ({ key }),
  rememberDownload: guid => guid,
  forgetDownload: vi.fn(),
}))

const { useOfflineDownload } = await import('src/features/downloads/useOfflineDownload')

let scope

function run(guid = 'media-1', options = {}) {
  scope = effectScope()
  return scope.run(() => useOfflineDownload(ref(guid), options))
}

beforeEach(() => {
  vi.clearAllMocks()
  storeMock.findManifestItem.mockReturnValue({ download_url: 'https://s/x.mkv?sig=1' })
  storeMock.fetchManifest.mockResolvedValue({})
  nativeMock.onNativeDownloadEvent.mockReturnValue(() => {})
})

afterEach(() => {
  scope?.stop()
})

describe('useOfflineDownload', () => {
  it('never queues or starts a disabled download', async () => {
    permit.mockResolvedValueOnce(false).mockResolvedValueOnce(false)
    const download = run()
    await download.start()
    expect(download.allowed.value).toBe(false)
    expect(storeMock.requestOfflineSync).not.toHaveBeenCalled()
    expect(nativeMock.startNativeDownload).not.toHaveBeenCalled()
  })

  it('recognises a completed copy when returning to the item', async () => {
    nativeMock.localPlaybackUrl.mockResolvedValueOnce('file:///offline/test.mkv')
    const download = run()
    await vi.waitFor(() => expect(download.status.value).toBe('ready'))
    expect(download.progress.value).toBe(100)
  })

  it('queues, downloads and reports the states in order', async () => {
    const download = run()

    await download.start()

    expect(storeMock.requestOfflineSync).toHaveBeenCalledWith(['media-1'])
    expect(nativeMock.startNativeDownload).toHaveBeenCalledWith({
      mediaGuid: 'media-1',
      url: 'https://s/x.mkv?sig=1',
    })

    const reported = storeMock.updateOfflineItem.mock.calls.map(([, fields]) => fields.status)
    expect(reported).toEqual(['queued', 'downloading'])
    expect(download.status.value).toBe('downloading')
  })

  it('fails visibly when the server never offers a URL', async () => {
    storeMock.findManifestItem.mockReturnValue(null)
    const download = run('media-1', { attempts: 2, delayMs: 1 })

    await download.start()

    expect(download.status.value).toBe('failed')
    expect(download.error.value).toMatch(/keine Download-URL/)
    // Nothing was downloaded — a failed queue must not touch the plugin.
    expect(nativeMock.startNativeDownload).not.toHaveBeenCalled()
    expect(storeMock.updateOfflineItem).toHaveBeenLastCalledWith(
      'media-1',
      expect.objectContaining({ status: 'failed' }),
    )
  })

  it('mirrors progress and completion from the plugin events', async () => {
    let handler
    nativeMock.onNativeDownloadEvent.mockImplementation((fn) => {
      handler = fn
      return () => {}
    })

    const download = run()
    await download.start()

    handler('download:progress', { mediaGuid: 'media-1', downloaded: 50, total: 200 })
    expect(download.status.value).toBe('downloading')
    expect(download.progress.value).toBe(25)

    handler('download:done', { mediaGuid: 'media-1', path: '/p', bytes: 200 })
    expect(download.status.value).toBe('ready')
    expect(download.progress.value).toBe(100)
    expect(storeMock.updateOfflineItem).toHaveBeenLastCalledWith(
      'media-1',
      expect.objectContaining({ status: 'ready', downloadedBytes: 200, totalBytes: 200 }),
    )
  })

  it('ignores events for a different item', async () => {
    let handler
    nativeMock.onNativeDownloadEvent.mockImplementation((fn) => {
      handler = fn
      return () => {}
    })

    const download = run()
    await download.start()

    handler('download:done', { mediaGuid: 'other', bytes: 1 })
    expect(download.status.value).toBe('downloading')
  })

  it('reports a failed transfer instead of leaving the bar stuck', async () => {
    let handler
    nativeMock.onNativeDownloadEvent.mockImplementation((fn) => {
      handler = fn
      return () => {}
    })

    const download = run()
    await download.start()

    handler('download:error', { mediaGuid: 'media-1', message: 'HTTP 404' })
    expect(download.status.value).toBe('failed')
    expect(download.error.value).toBe('HTTP 404')
  })

  it('unsubscribes when the component scope ends', async () => {
    const unsubscribe = vi.fn()
    nativeMock.onNativeDownloadEvent.mockReturnValue(unsubscribe)

    const download = run()
    await download.start()
    scope.stop()

    expect(unsubscribe).toHaveBeenCalled()
  })

  it('removes the file and reports it', async () => {
    const download = run()
    await download.remove()

    expect(nativeMock.removeNativeDownload).toHaveBeenCalledWith('media-1')
    expect(storeMock.updateOfflineItem).toHaveBeenCalledWith(
      'media-1',
      expect.objectContaining({ status: 'removed' }),
    )
  })

  it('exposes whether this client can download at all', () => {
    nativeMock.canDownloadNatively.mockReturnValue(false)
    expect(run().canDownload).toBe(false)
    nativeMock.canDownloadNatively.mockReturnValue(true)
    expect(run().canDownload).toBe(true)
  })
})

it('checks Wi-Fi before queueing and pins automatic transfers to Wi-Fi', async () => {
  const d = run('ep2', { wifiOnly: true })
  nativeMock.canPrefetch.mockResolvedValueOnce(false)
  await d.start()
  expect(storeMock.requestOfflineSync).not.toHaveBeenCalled()
  await d.start()
  expect(nativeMock.startNativeDownload).toHaveBeenCalledWith(expect.objectContaining({ wifiOnly: true }))
})

it('preserves an existing manual download', async () => {
  nativeMock.localPlaybackUrl.mockResolvedValue('file:///existing')
  const d = run('ep3', { wifiOnly: true })
  await d.start()
  expect(storeMock.requestOfflineSync).not.toHaveBeenCalled()
  expect(nativeMock.startNativeDownload).not.toHaveBeenCalled()
})
