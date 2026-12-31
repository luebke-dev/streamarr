import { afterEach, expect, it, vi } from 'vitest'
import { reactive, ref, nextTick } from 'vue'
import { flushPromises } from '@vue/test-utils'
import { notificationArtwork } from 'src/features/library/artwork/usePosterSource'
import { getMyDevices } from 'src/shared/devices/deviceApi'
import {
  watchAndroidRemote,
  selectAndroidRemote,
} from 'src/features/remote-control/androidRemoteMedia'

vi.mock('src/features/library/artwork/usePosterSource', () => ({
  notificationArtwork: vi.fn(async () => 'JPEG'),
}))
vi.mock('src/shared/devices/deviceApi', () => ({ getMyDevices: vi.fn() }))
vi.mock('src/features/library/mediaApi', () => ({
  getMediaSummary: async () => ({
    show_title: 'Series',
    title: 'The Return',
    season_number: 1,
    episode_number: 6,
    extra_data: { still_path: '/still.jpg' },
  }),
}))
vi.mock('src/platform/authStorage', () => ({
  getServerUrl: () => 'https://test.local',
  getConfiguredServerUrl: () => 'https://test.local',
}))
const device = {
  device_id: 'desktop-a',
  user_id: 'me',
  is_ws_connected: true,
  current_media_guid: 'ep',
  current_media_type: 'episode',
  name: 'PC',
  is_playing: true,
  current_playback_position: 20,
  current_playback_duration: 1500,
  device_info: { capabilities: { supported_commands: ['pause', 'resume', 'seek'] } },
}
let stop
afterEach(() => {
  stop?.()
  selectAndroidRemote({})
  vi.unstubAllGlobals()
  vi.useRealTimers()
})
function run(items) {
  const publish = vi.fn().mockResolvedValue()
  vi.stubGlobal('Capacitor', { Plugins: { StreamarrPlayer: { remoteMedia: publish } } })
  const auth = reactive({
    initialized: true,
    isLoggedIn: true,
    user: { guid: 'me' },
    deviceId: 'phone',
  })
  const ws = {
    currentPlayback: ref({}),
    isConnected: ref(true),
    onReconnected: vi.fn(),
    offReconnected: vi.fn(),
    onGlobalEvent: vi.fn(),
    offGlobalEvent: vi.fn(),
  }
  getMyDevices.mockResolvedValue(items)
  const audio = ref(false)
  stop = watchAndroidRemote(auth, ws, audio)
  return { auth, ws, audio, publish, event: ws.onGlobalEvent.mock.calls[0][1] }
}
it('returns to remote music when the local queue ends, even with a stale socket status', async () => {
  const { ws, audio, publish } = run([
    { ...device, current_media_type: 'audio', current_media_title: 'Other song' },
  ])
  await flushPromises()
  const remote = { title: 'Other song', device: 'desktop-a', kind: 'audio' }
  expect(publish.mock.lastCall[0].sessions[0]).toMatchObject(remote)
  ws.currentPlayback.value = { mediaType: 'audio', mediaGuid: 'local-song' }
  audio.value = true
  await nextTick()
  expect(publish).toHaveBeenLastCalledWith({ localPlayback: true })
  audio.value = false
  await flushPromises()
  expect(publish.mock.lastCall[0].sessions[0]).toMatchObject(remote)
})
it('mirrors only connected devices owned by the account', async () => {
  const { publish } = run([
    { ...device, user_id: 'other' },
    { ...device, is_ws_connected: false },
    { ...device, device_id: 'phone' },
  ])
  await flushPromises()
  expect(publish).toHaveBeenLastCalledWith({})
})
it('reports episode progress, pause and stop via the same Android session', async () => {
  const { publish, event } = run([{ ...device }])
  await flushPromises()
  expect(publish.mock.lastCall[0].sessions[0]).toEqual(
    expect.objectContaining({
      device: 'desktop-a',
      title: 'Series - S01E06: The Return',
      art: 'JPEG',
      position: 20,
      playing: true,
      commands: ['pause', 'resume', 'seek'],
    }),
  )
  event({
    device_id: 'desktop-a',
    media_guid: 'ep',
    media_type: 'episode',
    position_seconds: 44,
    is_playing: false,
  })
  expect(publish.mock.lastCall[0].sessions[0]).toEqual(
    expect.objectContaining({ position: 44, playing: false }),
  )
  event({ device_id: 'desktop-a', media_guid: null })
  expect(publish).toHaveBeenLastCalledWith({})
})
it('yields to manual selection and local playback and clears on logout', async () => {
  const { publish, ws, auth } = run([{ ...device }])
  await flushPromises()
  selectAndroidRemote({ owner: 'me', device: 'tv', guid: 'test', kind: 'audio' })
  await nextTick()
  expect(publish.mock.lastCall[0].sessions[1]).toEqual({
    owner: 'me',
    device: 'tv',
    guid: 'test',
    kind: 'audio',
  })
  selectAndroidRemote({})
  await nextTick()
  expect(publish.mock.lastCall[0].sessions).toEqual([
    expect.objectContaining({ device: 'desktop-a' }),
  ])
  ws.currentPlayback.value = { mediaGuid: 'local' }
  await nextTick()
  expect(publish).toHaveBeenLastCalledWith({ localPlayback: true })
  ws.currentPlayback.value = {}
  await flushPromises()
  auth.isLoggedIn = false
  await flushPromises()
  expect(publish).toHaveBeenLastCalledWith({})
})
it.each(['movie', 'episode'])('refreshes %s scenes on ten-second boundaries', async (kind) => {
  notificationArtwork.mockClear()
  const { publish, event } = run([{ ...device, current_media_type: kind }])
  await flushPromises()
  expect(notificationArtwork).toHaveBeenCalledWith('/api/devices/by-id/desktop-a/scene/ep')
  const update = (position_seconds) =>
    event({
      device_id: 'desktop-a',
      media_guid: 'ep',
      media_type: kind,
      position_seconds,
      is_playing: true,
    })
  update(25)
  await flushPromises()
  expect(publish.mock.calls.filter(([data]) => data.sessions?.[0]?.art)).toHaveLength(1)
  update(31)
  await flushPromises()
  expect(publish.mock.calls.filter(([data]) => data.sessions?.[0]?.art)).toHaveLength(2)
})
it('discards late artwork after playback stops', async () => {
  let finish
  notificationArtwork.mockResolvedValue(null)
  notificationArtwork.mockImplementationOnce(
    () =>
      new Promise((resolve) => {
        finish = resolve
      }),
  )
  const { publish, event } = run([{ ...device }])
  await flushPromises()
  event({ device_id: 'desktop-a', media_guid: null })
  finish('expired')
  await flushPromises()
  expect(publish).toHaveBeenLastCalledWith({})
  expect(publish.mock.calls.some(([data]) => data.sessions?.[0]?.art === 'expired')).toBe(false)
})

it('keeps the episode still when no seek preview exists', async () => {
  notificationArtwork.mockImplementation(async (url) => (url.includes('/scene/') ? null : 'still'))
  const { publish } = run([{ ...device }])
  await flushPromises()
  expect(publish.mock.lastCall[0].sessions[0]).toEqual(
    expect.objectContaining({ art: 'still', title: 'Series - S01E06: The Return' }),
  )
})

it.each(['game', 'GAMES', 'photo', 'home_video', 'unknown', null])(
  'rejects %s even on a manual target',
  async (kind) => {
    const { publish, event } = run([{ ...device }])
    await flushPromises()
    event({ device_id: 'desktop-a', media_guid: 'other', media_type: kind, is_playing: true })
    selectAndroidRemote({ owner: 'me', device: 'tv', guid: 'other', kind })
    await nextTick()
    expect(publish).toHaveBeenLastCalledWith({})
  },
)

it('keeps the existing card during a failed refresh but clears it on revoked access', async () => {
  const { publish } = run([{ ...device }])
  await flushPromises()
  expect(publish.mock.lastCall[0].sessions).toHaveLength(1)
  publish.mockClear()
  getMyDevices.mockRejectedValueOnce(new Error('timeout'))
  document.dispatchEvent(new Event('visibilitychange'))
  await flushPromises()
  expect(publish).not.toHaveBeenCalled()
  getMyDevices.mockRejectedValueOnce({ response: { status: 403 } })
  document.dispatchEvent(new Event('visibilitychange'))
  await flushPromises()
  expect(publish).toHaveBeenLastCalledWith({})
})

it('keeps the active media card on a socket interruption and follows HTTP until reconnected', async () => {
  vi.useFakeTimers()
  const { ws, publish } = run([{ ...device }])
  await flushPromises()
  publish.mockClear()
  ws.isConnected.value = false
  await nextTick()
  expect(publish).not.toHaveBeenCalled()
  getMyDevices.mockResolvedValueOnce([{ ...device, current_playback_position: 33 }])
  await vi.advanceTimersByTimeAsync(10000)
  expect(publish.mock.lastCall[0].sessions[0].position).toBe(33)
  getMyDevices.mockResolvedValueOnce([])
  ws.isConnected.value = true
  ws.onReconnected.mock.lastCall[0]()
  await flushPromises()
  expect(publish).toHaveBeenLastCalledWith({})
})

it('recovers after the first Link snapshot fails before any card has appeared', async () => {
  vi.useFakeTimers()
  getMyDevices.mockRejectedValueOnce(new Error('network changed'))
  const { publish } = run([{ ...device }])
  await flushPromises()
  expect(publish).not.toHaveBeenCalled()
  await vi.advanceTimersByTimeAsync(10000)
  expect(publish.mock.lastCall[0].sessions[0].guid).toBe('ep')
})

it('keeps browser and tablet sessions separate even for the same episode', async () => {
  const { publish, event } = run(
    ['browser', 'tablet', 'phone'].map((device_id) => ({ ...device, device_id })),
  )
  await flushPromises()
  const rows = () => publish.mock.lastCall[0].sessions
  expect(rows().map((d) => d.device)).toEqual(['browser', 'tablet'])
  event({
    device_id: 'tablet',
    media_guid: 'ep',
    media_type: 'episode',
    position_seconds: 79,
    is_playing: false,
  })
  expect(rows().map((d) => [d.device, d.playing, d.position])).toEqual([
    ['browser', true, 20],
    ['tablet', false, 79],
  ])
  event({ device_id: 'browser', media_guid: null })
  expect(rows().map((d) => d.device)).toEqual(['tablet'])
})
