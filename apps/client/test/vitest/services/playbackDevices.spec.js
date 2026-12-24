import { afterEach, expect, it, vi } from 'vitest'
import { flushPromises } from '@vue/test-utils'
import { getMyDevices } from 'src/services/mediaComponentsService'
import { watchPlaybackDevices } from 'src/services/playbackDevices'

vi.mock('src/services/mediaComponentsService', () => ({ getMyDevices: vi.fn() }))
vi.mock('src/platform/authStorage', () => ({ getConfiguredServerUrl: () => 'https://test.local' }))

const active = { user_id: 'owner', device_id: 'desk', is_ws_connected: true }
const stop = []
afterEach(() => {
  for (const unsubscribe of stop.splice(0)) unsubscribe()
  vi.useRealTimers()
  getMyDevices.mockReset()
})

function socket() {
  return {
    onGlobalEvent: vi.fn(),
    offGlobalEvent: vi.fn(),
    onReconnected: vi.fn(),
    offReconnected: vi.fn(),
    isConnected: { value: true },
  }
}

function follow(ws, user = 'owner') {
  const listener = { snapshot: vi.fn(), update: vi.fn(), resume: vi.fn(), revoked: vi.fn() }
  const unsubscribe = watchPlaybackDevices(ws, user, 'phone', listener)
  stop.push(unsubscribe)
  return { ...listener, unsubscribe }
}

it('shares a single private device feed between home and Android controls until both close', async () => {
  vi.useFakeTimers()
  const ws = socket()
  getMyDevices.mockResolvedValue({
    items: [
      active,
      { ...active, user_id: 'other' },
      { ...active, device_id: 'phone' },
      { ...active, is_ws_connected: false },
    ],
  })
  const home = follow(ws)
  const android = follow(ws)
  await flushPromises()
  expect(getMyDevices).toHaveBeenCalledTimes(1)
  expect(ws.onGlobalEvent).toHaveBeenCalledTimes(1)
  for (const listener of [home, android]) expect(listener.snapshot).toHaveBeenCalledWith([active])
  const onPlayback = ws.onGlobalEvent.mock.calls[0][1]
  onPlayback({ device_id: 'phone' })
  expect(home.update).not.toHaveBeenCalled()
  home.unsubscribe()
  onPlayback({ device_id: 'desk' })
  expect(android.update).toHaveBeenCalledTimes(1)
  expect(home.update).not.toHaveBeenCalled()
  expect(ws.offGlobalEvent).not.toHaveBeenCalled()
  android.unsubscribe()
  expect(ws.offGlobalEvent).toHaveBeenCalledWith('device_playback', onPlayback)
  expect(vi.getTimerCount()).toBe(0)
})

it('drops late snapshots at account change and only resumes the new owner', async () => {
  const ws = socket()
  let resolve
  getMyDevices
    .mockReturnValueOnce(
      new Promise((done) => {
        resolve = done
      }),
    )
    .mockResolvedValue({ items: [active] })
  const old = follow(ws)
  await flushPromises()
  old.unsubscribe()
  const next = follow(ws, 'other')
  resolve({ items: [active] })
  await flushPromises()
  expect(old.snapshot).not.toHaveBeenCalled()
  expect(next.snapshot).toHaveBeenCalledWith([])
  window.dispatchEvent(new Event('online'))
  await flushPromises()
  expect(old.resume).not.toHaveBeenCalled()
  expect(next.resume).toHaveBeenCalledTimes(1)
})
