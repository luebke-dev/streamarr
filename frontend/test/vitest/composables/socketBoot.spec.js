import { expect, it, vi } from 'vitest'
import { effectScope, nextTick, reactive } from 'vue'
import boot from 'src/boot/websocket'

const socket = vi.hoisted(() => ({
  connect: vi.fn(),
  disconnect: vi.fn(),
  onGlobalEvent: vi.fn(),
}))
vi.mock('src/composables/useWebSocket', () => ({ useWebSocket: () => socket }))
vi.mock('src/stores/auth', () => ({ useAuthStore: () => auth }))
vi.mock('src/utils/authStorage', () => ({ getServerUrl: () => 'https://example.test' }))

const auth = reactive({ isAuthenticated: false, accessToken: null })

it('opens one socket on login and preserves subscriptions only on token rotation', async () => {
  const scope = effectScope()
  try {
    scope.run(() => boot({ app: { config: { globalProperties: {} } } }))
    socket.disconnect.mockClear()
    auth.isAuthenticated = true
    auth.accessToken = 'first'
    await nextTick()
    expect(socket.connect).toHaveBeenCalledTimes(1)
    expect(socket.disconnect).not.toHaveBeenCalled()
    auth.accessToken = 'second'
    await nextTick()
    expect(socket.connect).toHaveBeenCalledTimes(2)
    expect(socket.disconnect).toHaveBeenCalledExactlyOnceWith({ clearHandlers: false })
    auth.isAuthenticated = false
    auth.accessToken = null
    await nextTick()
    expect(socket.disconnect).toHaveBeenLastCalledWith()
    expect(socket.connect).toHaveBeenCalledTimes(2)
  } finally {
    scope.stop()
  }
})
