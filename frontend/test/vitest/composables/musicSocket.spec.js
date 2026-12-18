import { expect, it, vi } from 'vitest'
import { useWebSocket } from 'src/composables/useWebSocket'

vi.mock('src/utils/authStorage', () => ({
  getAccessToken: () => 'test',
  getServerUrl: () => 'https://example.test',
}))
vi.mock('src/utils/deviceIdentity', () => ({ getStoredDeviceId: () => 'test' }))

it('routes music additions only to the subscribed parent and stops on navigation', () => {
  let socket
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
    ws.unsubscribe('media_item', 'artist', artist)
    emit()
    expect(artist).toHaveBeenCalledTimes(3)
  } finally {
    ws.disconnect()
    vi.unstubAllGlobals()
  }
})
