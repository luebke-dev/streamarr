import { beforeEach, expect, it, vi } from 'vitest'
import { useWebSocket } from 'src/shared/api/useWebSocket'

vi.mock('src/platform/authStorage', () => ({
  getAccessToken: () => 'test',
  getServerUrl: () => 'https://example.test',
}))
vi.mock('src/shared/session/deviceIdentity', () => ({
  getStoredDeviceId: () => 'test',
  generateDeviceId: () => crypto.randomUUID(),
  getDeviceInfo: () => ({}),
}))

let socket
beforeEach(() => {
  vi.stubGlobal(
    'WebSocket',
    class {
      static CONNECTING = 0
      static OPEN = 1
      readyState = 1
      constructor() {
        socket = this
      }
      send = vi.fn()
      close() {}
    },
  )
})

it('routes music additions only to the subscribed parent and stops on navigation', () => {
  const ws = useWebSocket()
  const artist = vi.fn()
  const album = vi.fn()
  try {
    ws.connect()
    socket.onopen()
    ws.subscribe('media_item', 'artist', artist)
    ws.subscribe('media_item', 'album', album)
    const data = { media_item_id: 'artist' }
    const emit = () =>
      socket.onmessage({ data: JSON.stringify({ event: 'children_updated', data }) })
    emit()
    expect(artist).toHaveBeenCalledWith('children_updated', data)
    expect(album).not.toHaveBeenCalled()
    const reconcile = vi.fn()
    ws.onReconnected(reconcile)
    const previous = socket
    ws.disconnect({ clearHandlers: false })
    ws.connect()
    socket.onopen()
    previous.onclose({ code: 1006 })
    previous.onmessage({ data: JSON.stringify({ event: 'children_updated', data }) })
    expect(ws.isConnected.value).toBe(true)
    expect(artist).toHaveBeenCalledTimes(1)
    expect(reconcile).toHaveBeenCalledTimes(1)
    expect(socket.send).toHaveBeenCalledWith(
      JSON.stringify({ action: 'subscribe', resource_type: 'media_item', resource_id: 'artist' }),
    )
    emit()
    expect(artist).toHaveBeenCalledTimes(2)
    socket.onmessage({ data: JSON.stringify({ event: 'download_updated', data }) })
    expect(artist).toHaveBeenLastCalledWith('download_updated', data)
    socket.onmessage({ data: JSON.stringify({ event: 'metadata_updated', data }) })
    expect(artist).toHaveBeenLastCalledWith('metadata_updated', data)
    expect(album).not.toHaveBeenCalled()
    ws.unsubscribe('media_item', 'artist', artist)
    emit()
    expect(artist).toHaveBeenCalledTimes(4)
  } finally {
    ws.disconnect()
    vi.unstubAllGlobals()
  }
})

it('coalesces duplicate progress without delaying commands, queues or idle presence', () => {
  vi.useFakeTimers()
  const ws = useWebSocket()
  const reports = () =>
    socket.send.mock.calls
      .map(([s]) => JSON.parse(s))
      .filter((msg) => msg.action === 'device_status')
  const track = { isPlaying: true, mediaGuid: 'id', mediaType: 'audio' }
  try {
    ws.connect()
    socket.onopen()
    for (let i = 0; i < 40; i++) {
      ws.updatePlaybackStatus({ ...track, position: i / 4 })
      vi.advanceTimersByTime(250)
    }
    expect(reports()).toHaveLength(10)
    expect(ws.currentPlayback.value.position).toBe(9.75)
    ws.updatePlaybackStatus({ ...track, position: 9.75, queue: { ids: ['id'], index: 0 } })
    expect(reports().at(-1).music_queue.ids).toEqual(['id'])
    ws.updatePlaybackStatus({ ...track, position: 9.75, isPlaying: false })
    expect(reports()).toHaveLength(12)
    vi.advanceTimersByTime(5000)
    expect(reports()).toHaveLength(13)
    ws.clearPlaybackStatus()
    ws.clearPlaybackStatus()
    expect(reports()).toHaveLength(14)
    expect(reports().at(-1).media_guid).toBeNull()
    ws.disconnect()
    ws.connect()
    socket.onopen()
    ws.clearPlaybackStatus()
    expect(reports()).toHaveLength(1)
  } finally {
    ws.disconnect()
    vi.useRealTimers()
    vi.unstubAllGlobals()
  }
})

it('recovers half-open transports and republishes playback on server restart', async () => {
  vi.useFakeTimers()
  const ws = useWebSocket()
  try {
    ws.connect()
    const first = socket
    first.onopen()
    ws.updatePlaybackStatus({ mediaGuid: 'playing', position: 27 })
    const report = () =>
      socket.send.mock.calls.map(([s]) => JSON.parse(s)).find((p) => p.action === 'device_status')
    const instance = report().playback_instance
    expect(instance).toMatch(/^[a-f0-9-]{36}$/)
    await vi.advanceTimersByTimeAsync(47000)
    expect(socket).not.toBe(first)
    socket.onopen()
    expect(socket.send).toHaveBeenCalledWith(expect.stringContaining('"position":27'))
    expect(report().playback_instance).toBe(instance)
    const second = socket
    await second.onclose({ code: 1000 })
    await vi.advanceTimersByTimeAsync(2100)
    expect(socket).not.toBe(second)
    socket.onopen()
    await vi.advanceTimersByTimeAsync(30000)
    const third = socket
    third.onmessage({ data: JSON.stringify({ event: 'pong' }) })
    await vi.advanceTimersByTimeAsync(16000)
    expect(socket).toBe(third)
    ws.disconnect()
    expect(ws.currentPlayback.value.mediaGuid).toBeNull()
    ws.connect()
    socket.onopen()
    ws.updatePlaybackStatus({ mediaGuid: 'other', position: 2 })
    expect(report().playback_instance).not.toBe(instance)
  } finally {
    ws.disconnect()
    vi.useRealTimers()
    vi.unstubAllGlobals()
  }
})

it('checks rejected handshakes and does not reconnect after logout during refresh', async () => {
  vi.useFakeTimers()
  const ws = useWebSocket()
  const recoverSession = vi.fn().mockResolvedValueOnce(undefined)
  try {
    ws.connect({ recoverSession })
    await socket.onclose({ code: 1006 })
    expect(recoverSession).toHaveBeenCalledWith(1006)
    await vi.advanceTimersByTimeAsync(2100)
    socket.onopen()
    const last = socket
    let finish
    recoverSession.mockReturnValueOnce(new Promise((r) => (finish = r)))
    const pending = socket.onclose({ code: 4001 })
    ws.disconnect()
    finish()
    await pending
    await vi.advanceTimersByTimeAsync(60000)
    expect(socket).toBe(last)
    expect(recoverSession).toHaveBeenLastCalledWith(4001)
  } finally {
    ws.disconnect()
    vi.useRealTimers()
    vi.unstubAllGlobals()
  }
})
