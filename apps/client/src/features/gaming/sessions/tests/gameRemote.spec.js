import { effectScope, nextTick, ref } from 'vue'
import { afterEach, expect, it, vi } from 'vitest'
import { useGameRemote } from 'src/features/gaming/sessions/useGameRemote'
import { otherOnlineDevices } from 'src/shared/devices/onlineDevices'

const events = vi.hoisted(() => ({
  onGlobalEvent: vi.fn(),
  offGlobalEvent: vi.fn(),
  onReconnected: vi.fn(),
  offReconnected: vi.fn(),
}))
vi.mock('src/shared/api/useWebSocket', () => ({ useWebSocket: () => events }))
const api = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn() }))
vi.mock('src/shared/api/client', () => ({ api }))
vi.mock('src/shared/session/auth', () => ({ useAuthStore: () => ({ deviceId: 'phone' }) }))
const pc = { device_id: 'my/pc', is_ws_connected: true }
const session = {
  data: {
    device: pc,
    capabilities: {
      supported_commands: ['play_command', 'pause', 'skip_forward', 'seek', 'volume'],
    },
    now_playing: { media_title: 'House', is_playing: true },
  },
}
let scope
function setup(visible = ref(false)) {
  api.get.mockResolvedValue(session)
  scope = effectScope()
  return scope.run(() => useGameRemote(visible))
}
afterEach(() => {
  scope.stop()
  vi.useRealTimers()
  vi.resetAllMocks()
})

it('only lists other online devices and disconnects without stopping playback', async () => {
  const game = setup()
  expect(
    otherOnlineDevices([pc, { ...pc, device_id: 'phone' }, { device_id: 'offline' }], 'phone'),
  ).toEqual([pc])
  await game.select(pc)
  await game.action('close')
  expect(game.remote.targetDevice).toBeNull()
  expect(api.post).not.toHaveBeenCalled()
})

it('targets only the selected player and respects its capabilities', async () => {
  const game = setup()
  await game.select(pc)
  await game.action('pause')
  await game.action('forward')
  await game.send('seek', { position: 63 })
  await game.send('volume', { level: 0.7 })
  await game.send('play_command', { guid: 'episode', position: 23 })
  await game.action('next')
  const url = '/api/devices/by-id/my%2Fpc/'
  expect(api.post.mock.calls).toEqual([
    ...[
      ['pause', {}],
      ['skip_forward', { seconds: 10 }],
      ['seek', { position: 63 }],
      ['volume', { level: 0.7 }],
    ].map(([command, payload]) => [
      url + 'commands',
      { command, payload, from_device_id: 'phone' },
    ]),
    [
      url + 'playing',
      expect.objectContaining({ item_ids: ['episode'], start_position_seconds: 23 }),
    ],
  ])
})

it('ignores a late response from a previous target', async () => {
  const game = setup()
  let resolve
  api.get.mockReturnValueOnce(new Promise((r) => (resolve = r)))
  const old = game.select({ ...pc, device_id: 'old' })
  await game.select(pc)
  resolve({ data: null })
  await old
  expect(game.remote.targetNowPlaying.media_title).toBe('House')
})

it('polls only when controls are visible and releases timers on unmount', async () => {
  vi.useFakeTimers()
  const visible = ref(false)
  const game = setup(visible)
  await game.select(pc)
  await vi.advanceTimersByTimeAsync(6000)
  expect(api.get).toHaveBeenCalledTimes(1)
  visible.value = true
  await nextTick()
  await vi.advanceTimersByTimeAsync(3000)
  expect(api.get).toHaveBeenCalledTimes(3)
  scope.stop()
  await vi.advanceTimersByTimeAsync(6000)
  expect(api.get).toHaveBeenCalledTimes(3)
})

it('applies live volume, progress and title only for the selected device', async () => {
  const game = setup()
  api.get.mockResolvedValueOnce(structuredClone(session))
  await game.select(pc)
  const [event, update] = events.onGlobalEvent.mock.calls[0]
  expect(event).toBe('device_playback')
  const status = {
    device_id: 'other',
    media_guid: 'episode',
    media_title: 'Next episode',
    position_seconds: 18,
    updated_at: '2026-12-01T10:11:12Z',
    volume: 0.7,
    is_playing: false,
  }
  update(status)
  expect(game.remote.targetNowPlaying.media_title).toBe('House')
  update({ ...status, device_id: pc.device_id })
  expect(game.remote.targetNowPlaying.position_seconds).toBe(18)
  expect(game.remote.targetNowPlaying.media_title).toBe('Next episode')
  expect(game.toggle.value).toBe('resume')
  expect(game.volume.value).toBe(0.7)
  update({ ...status, device_id: pc.device_id, updated_at: '2026-12-01T09:00:00Z', volume: 0 })
  expect(game.volume.value).toBe(0.7)
  scope.stop()
  expect(events.offGlobalEvent).toHaveBeenCalledWith(event, update)
})
