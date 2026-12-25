import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { effectScope, nextTick } from 'vue'
import { flushPromises, mount } from '@vue/test-utils'
import { useNowPlaying } from 'src/features/music/useNowPlaying'
import TrackIdentity from 'src/features/music/controls/TrackIdentity.vue'

const ws = vi.hoisted(() => ({
  onGlobalEvent: vi.fn(),
  offGlobalEvent: vi.fn(),
  onReconnected: vi.fn(),
  offReconnected: vi.fn(),
}))
const api = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn() }))
const metadata = vi.hoisted(() => vi.fn())
vi.mock('src/shared/api/useWebSocket', () => ({ useWebSocket: () => ws }))
vi.mock('src/shared/api/client', () => ({ api }))
vi.mock('src/shared/session/auth', () => ({ useAuthStore: () => ({ deviceId: 'phone' }) }))
vi.mock('src/features/library/mediaApi', () => ({ getMediaItem: metadata }))
vi.mock('src/features/playback/usePlay', async (original) => ({
  ...(await original()),
  getAudioFileUrl: vi.fn(),
  getPlaylistUrl: vi.fn(),
}))

const id = (n) => '13522222-2356-4567-a123-00000000000' + n
const pc = { name: 'PC', device_id: 'desk', is_ws_connected: true }
const track = {
  media_title: 'Soft Rain',
  media_type: 'music',
  media_guid: id(1),
  position_seconds: 17,
  duration_seconds: 55,
  is_playing: true,
  device_id: pc.device_id,
}
const session = () => ({
  data: {
    device: { ...pc },
    now_playing: { ...track },
    capabilities: { supported_commands: ['next', 'pause', 'seek'] },
  },
})
let scope
const setup = () => scope.run(() => useNowPlaying())
beforeEach(() => {
  setActivePinia(createPinia())
  scope = effectScope()
  api.get.mockImplementation(async () => session())
  api.post.mockResolvedValue({ data: {} })
  metadata.mockImplementation(
    async (guid) =>
      ({
        [id(1)]: { guid, title: 'Soft Rain', media_type: 'SONGS', parent_guid: id(2) },
        [id(2)]: { guid, title: 'Forecast', media_type: 'ALBUMS', parent_guid: id(3) },
        [id(3)]: { guid, title: 'The Clouds', media_type: 'ARTISTS' },
      })[guid],
  )
})
afterEach(() => {
  scope.stop()
  vi.useRealTimers()
  vi.resetAllMocks()
})

it('plays on the selected device and returns to the intact local queue on disconnect', async () => {
  const { remote, local, player, song, track: current } = setup()
  const queue = [{ guid: id(4), title: 'Local' }]
  local.$patch({ isVisible: true, currentTrack: queue[0], queue, queueIndex: 0, currentTime: 77 })
  remote.setTargetDevice(pc)
  await flushPromises()
  expect(player.value.remote).toBe(true)
  expect(song.value).toBe(id(1))
  expect(current.value).toMatchObject({
    title: 'Soft Rain',
    artist: 'The Clouds',
    artistGuid: id(3),
    albumTitle: 'Forecast',
    albumGuid: id(2),
  })
  expect(player.value.hasNext).toBe(true)
  expect(player.value.hasPrevious).toBe(false)
  await player.value.previous()
  await player.value.next()
  await player.value.togglePlay()
  await player.value.seek(38)
  expect(api.post.mock.calls.map(([url, { command, payload }]) => [url, command, payload])).toEqual(
    ['next', 'pause', 'seek'].map((command) => [
      '/api/devices/by-id/desk/commands',
      command,
      command === 'seek' ? { position: 38 } : {},
    ]),
  )
  player.value.close()
  expect(player.value).toBe(local)
  expect(local.queue).toEqual(queue)
  expect(local.currentTime).toBe(77)
  expect(api.post).toHaveBeenCalledTimes(3)
})

it('keeps an event that arrived during loading, ignores other devices and never shows games as songs', async () => {
  let resolve
  api.get.mockReturnValueOnce(
    new Promise((done) => {
      resolve = done
    }),
  )
  const { remote, player, song, track: current } = setup()
  remote.setTargetDevice(pc)
  await nextTick()
  const [, update] = ws.onGlobalEvent.mock.calls[0]
  update({ ...track, position_seconds: 41, volume: 0.71, updated_at: '2026-01-01T10:00:02Z' })
  resolve(session())
  await flushPromises()
  expect(player.value.currentTime).toBe(41)
  expect(player.value.volume).toBe(0.71)
  update({ ...track, position_seconds: 9, device_id: 'elsewhere' })
  update({ ...track, updated_at: '2026-01-01T10:00:01Z' })
  expect(player.value.currentTime).toBe(41)
  update({ ...track, media_type: 'game', updated_at: '2026-01-01T10:00:03Z' })
  await nextTick()
  expect(current.value).toBeNull()
  expect(song.value).toBeNull()
  expect(player.value.canPlay).toBe(false)
  scope.stop()
  expect(ws.offGlobalEvent).toHaveBeenCalledWith('device_playback', update)
})

it('recovers missing controls even while playback events keep arriving', async () => {
  vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] })
  api.get.mockRejectedValueOnce(new Error('offline'))
  const { remote, player } = setup()
  remote.setTargetDevice(pc)
  await flushPromises()
  const [, update] = ws.onGlobalEvent.mock.calls[0]
  update(track)
  expect(player.value.canPlay).toBe(false)
  await vi.advanceTimersByTimeAsync(3000)
  expect(player.value.canPlay).toBe(true)
  update(track)
  await vi.advanceTimersByTimeAsync(3000)
  expect(api.get).toHaveBeenCalledTimes(2)
})

it('refreshes the selected receiver after reconnect and unsubscribes on disconnect', async () => {
  const { remote } = setup()
  remote.setTargetDevice(pc)
  await flushPromises()
  const [reconnected] = ws.onReconnected.mock.calls[0]
  await reconnected()
  window.dispatchEvent(new Event('online'))
  await flushPromises()
  expect(api.get).toHaveBeenCalledTimes(3)
  remote.clearTargetDevice()
  await nextTick()
  expect(ws.offReconnected).toHaveBeenCalledWith(reconnected)
  window.dispatchEvent(new Event('online'))
  expect(api.get).toHaveBeenCalledTimes(3)
})

it('does not replace video metadata with an earlier song lookup', async () => {
  let resolve
  metadata.mockReturnValueOnce(
    new Promise((done) => {
      resolve = done
    }),
  )
  const { remote, track: current, song } = setup()
  remote.setTargetDevice(pc)
  await flushPromises()
  remote.applyPlayback({
    ...track,
    media_type: 'episode',
    media_guid: id(8),
    media_title: 'New episode',
  })
  await nextTick()
  resolve({ title: 'Old song', media_type: 'SONGS', guid: id(1), parent_guid: id(2) })
  await flushPromises()
  expect(current.value).toMatchObject({ title: 'New episode', video: true })
  expect(song.value).toBeNull()
  expect(metadata).not.toHaveBeenCalledWith(id(2), expect.anything())
})

it('ignores a late cast result after switching back to Streamarr', async () => {
  let resolve
  api.get.mockReturnValueOnce(
    new Promise((done) => {
      resolve = done
    }),
  )
  const { remote, player } = setup()
  remote.setTargetDevice({ protocol: 'dlna', id: 'tv' })
  await nextTick()
  remote.setTargetDevice(pc)
  await flushPromises()
  resolve({ data: { transport_state: 'PLAYING', position: '00:42:00' } })
  await flushPromises()
  expect(remote.targetCastStatus).toBeNull()
  expect(player.value.currentTime).toBe(17)
})

it('uses the cast transport time and only enables its supported controls', async () => {
  api.get.mockResolvedValue({
    data: { position: '00:01:07', duration: '01:03:04', transport_state: 'PLAYING' },
  })
  const { remote, player } = setup()
  remote.setTargetDevice({ protocol: 'dlna', id: 'tv' })
  await flushPromises()
  expect(player.value.currentTime).toBe(67)
  expect(player.value.duration).toBe(3784)
  expect(player.value.hasNext).toBe(false)
  await player.value.togglePlay()
  expect(api.post).toHaveBeenCalledWith('/api/cast/targets/tv/commands', {
    command: 'pause',
    payload: {},
  })
})

it.each([true, false])(
  'opens the actual track, artist and album when compact=%s',
  async (compact) => {
    const wrapper = mount(TrackIdentity, {
      props: {
        compact,
        title: 'Soft Rain',
        track: {
          guid: id(1),
          artist: 'The Clouds',
          artistGuid: id(3),
          albumTitle: 'Forecast',
          albumGuid: id(2),
        },
      },
    })
    for (const selector of ['.track-title', '.artist', '.album'])
      await wrapper.get('button' + selector).trigger('click')
    expect(wrapper.emitted('details')).toEqual([[id(1)], [id(3)], [id(2)]])
    await wrapper.setProps({
      track: { guid: id(1), artist: 'Guest', albumTitle: 'Mix', albumGuid: id(2) },
    })
    expect(wrapper.find('button.artist').exists()).toBe(false)
    wrapper.unmount()
  },
)

it('uses the direction of a remote previous command only until the receiver changes tracks', async () => {
  const response = session()
  response.data.capabilities.supported_commands.push('previous')
  api.get.mockResolvedValue(response)
  const { remote, player } = setup()
  remote.setTargetDevice(pc)
  await flushPromises()
  const [, update] = ws.onGlobalEvent.mock.calls[0]
  await player.value.previous()
  update({ ...track, position_seconds: 45 })
  await nextTick()
  expect(player.value.queueStep).toBe(-1)
  update({ ...track, media_guid: id(2), media_title: 'Other' })
  await nextTick()
  expect(player.value.queueStep).toBe(1)
})
