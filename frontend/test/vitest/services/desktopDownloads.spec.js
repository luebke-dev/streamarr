import { it, expect, vi } from 'vitest'
import {
  startNativeDownload,
  listNativeDownloads,
  localPlaybackUrl,
  removeNativeDownload,
} from 'src/services/nativeOffline'
const invoke = vi.hoisted(() => vi.fn())
vi.mock('@tauri-apps/api/core', () => ({ invoke }))
vi.mock('src/utils/desktopPlatform', () => ({ isDesktopApp: () => true }))
vi.mock('src/utils/authStorage', () => ({
  getServerUrl: () => 'https://stream.test',
  getAccessToken: () => null,
}))
it('uses opaque local handles and only passes manifest IDs into the shell', async () => {
  const media = crypto.randomUUID(),
    source = crypto.randomUUID(),
    key = crypto.randomUUID()
  await startNativeDownload({
    mediaGuid: key,
    url: '/api/media/' + media + '/files/' + source + '/download',
  })
  expect(invoke).toHaveBeenCalledWith('offline_download', { media, source, key })
  await expect(startNativeDownload({ mediaGuid: key, url: '/api/other' })).rejects.toThrow()
  invoke.mockResolvedValue({ items: [{ mediaGuid: key, bytes: 1024 }] })
  expect(await listNativeDownloads()).toHaveLength(1)
  expect(await localPlaybackUrl(key)).toBe('streamarr-offline:' + key)
  expect(await localPlaybackUrl('missing')).toBeNull()
  await removeNativeDownload(key)
  expect(invoke).toHaveBeenCalledWith('offline_delete', { key })
})
