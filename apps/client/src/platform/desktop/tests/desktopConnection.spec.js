import { beforeEach, describe, expect, it, vi } from 'vitest'
vi.mock('@tauri-apps/api/core', () => ({ invoke: vi.fn() }))
vi.mock('src/platform/runtime', () => ({ isDesktopApp: vi.fn() }))
import { invoke } from '@tauri-apps/api/core'
import { isDesktopApp } from 'src/platform/runtime'
import { synchronizeDesktopConnection } from 'src/platform/desktop/desktopConnection'

describe('desktop connection metadata', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    localStorage.clear()
  })
  it('replaces stale webview URL and ID with the native profile identity', async () => {
    isDesktopApp.mockReturnValue(true)
    localStorage.setItem('streamarr-server-url', 'tauri://localhost')
    invoke.mockResolvedValue({
      server_url: 'https://streamarr.example/',
      device_id: 'desktop-fixed',
    })
    await synchronizeDesktopConnection()
    expect(invoke).toHaveBeenCalledWith('desktop_connection')
    expect(localStorage.getItem('streamarr-server-url')).toBe('https://streamarr.example')
    expect(localStorage.getItem('streamarr_device_id')).toBe('desktop-fixed')
  })
  it('does not touch web or mobile connection settings', async () => {
    isDesktopApp.mockReturnValue(false)
    expect(await synchronizeDesktopConnection()).toBeNull()
    expect(invoke).not.toHaveBeenCalled()
  })
  it.each(['http://server.example', 'http://127.0.0.1:3000', 'tauri://localhost'])(
    'rejects %s profiles',
    async (server_url) => {
      isDesktopApp.mockReturnValue(true)
      invoke.mockResolvedValue({ server_url, device_id: 'desktop-fixed' })
      await expect(synchronizeDesktopConnection()).rejects.toThrow()
      expect(localStorage.getItem('streamarr-server-url')).toBeNull()
    },
  )
})
