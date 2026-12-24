import { expect, it, vi } from 'vitest'
import { useWebSocket } from 'src/shared/api/useWebSocket'

vi.mock('src/platform/authStorage', () => ({
  getAccessToken: () => 'example-access',
  getServerUrl: () => 'https://app.example.test',
}))
vi.mock('src/shared/session/deviceIdentity', () => ({
  getStoredDeviceId: () => 'test-device',
}))

it('negotiates the session without a bearer token in the URL', () => {
  const calls = []
  class Socket {
    static OPEN = 1
    static CONNECTING = 0

    constructor(...args) {
      calls.push(args)
    }

    close() {}
  }
  vi.stubGlobal('WebSocket', Socket)
  const { connect, disconnect } = useWebSocket()
  try {
    connect()
    expect(calls).toEqual([
      [
        'wss://app.example.test/api/ws?device_id=test-device',
        ['streamarr.v1', 'auth.example-access'],
      ],
    ])
  } finally {
    disconnect()
    vi.unstubAllGlobals()
  }
})
