import { expect, it, vi } from 'vitest'
import { effectScope, nextTick, reactive } from 'vue'
import boot from 'src/boot/websocket'

const socket = vi.hoisted(() => ({
  connect: vi.fn(),
  disconnect: vi.fn(),
  onGlobalEvent: vi.fn(),
}))
vi.mock('src/shared/api/useWebSocket', () => ({ useWebSocket: () => socket }))
vi.mock('src/shared/session/auth', () => ({ useAuthStore: () => auth }))
vi.mock('src/platform/authStorage', () => ({ getServerUrl: () => 'https://example.test' }))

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

it('uses the existing refresh flow for expiry and clears revoked devices', async () => {
  const scope = effectScope()
  auth.refreshAccessToken = vi.fn()
  auth.clearAuthState = vi.fn()
  const router = { replace: vi.fn() }
  try {
    auth.isAuthenticated = true
    auth.accessToken = 'access'
    scope.run(() => boot({ router, app: { config: { globalProperties: {} } } }))
    const { recoverSession } = socket.connect.mock.calls.at(-1)[0]
    await recoverSession(4001)
    expect(auth.refreshAccessToken).toHaveBeenCalledTimes(1)
    expect(auth.clearAuthState).not.toHaveBeenCalled()
    await recoverSession(4003)
    expect(auth.clearAuthState).toHaveBeenCalledTimes(1)
    expect(router.replace).toHaveBeenCalledWith('/auth/login')
  } finally {
    scope.stop()
  }
})
