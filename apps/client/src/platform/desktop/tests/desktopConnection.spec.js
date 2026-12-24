import { beforeEach, describe, expect, it, vi } from 'vitest'
vi.mock('@tauri-apps/api/core', () => ({ invoke: vi.fn() }))
vi.mock('src/platform/runtime', () => ({ isDesktopApp: vi.fn() }))
import { invoke } from '@tauri-apps/api/core'
import { isDesktopApp } from 'src/platform/runtime'
import {
  synchronizeDesktopConnection,
  registerDesktopControls,
} from 'src/platform/desktop/desktopConnection'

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
  it('registers measured capabilities only for the matching native device', async () => {
    invoke.mockImplementation(async (command) =>
      command === 'desktop_connection'
        ? { device_id: 'native' }
        : {
            video_codecs: ['h264'],
            audio_codecs: ['aac'],
            containers: ['mkv'],
            max_resolution: '1080p',
            app_name: 'Streamarr Desktop',
            app_version: 'test',
          },
    )
    const api = {
      get: vi
        .fn()
        .mockResolvedValueOnce({
          data: {
            items: [
              { device_id: 'other', guid: 'wrong' },
              { device_id: 'native', guid: 'right' },
            ],
          },
        })
        .mockResolvedValueOnce({ data: {} }),
      put: vi.fn(),
    }
    await registerDesktopControls(api)
    expect(api.put).toHaveBeenCalledWith(
      '/api/devices/me/right/capabilities',
      expect.objectContaining({
        supported_video_codecs: ['h264'],
        supports_remote_play_media: true,
        supports_play_queue: true,
      }),
    )
    expect(api.put.mock.calls[0][1].supported_commands).toContain('pause')
    expect(api.put.mock.calls[0][1].supported_commands).toContain('play_game')
    expect(api.put.mock.calls[0][1].game_resolutions).toEqual(
      expect.arrayContaining(['auto', 'side-by-side', '5120x1440', '2560x1440', '3440x1440']),
    )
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
