import { beforeEach, afterEach, describe, it, expect, vi } from 'vitest'
import {
  ACCESS_TOKEN_KEY,
  REFRESH_TOKEN_KEY,
  SERVER_URL_KEY,
  restoreNativeSession,
  setServerUrl,
  getAccessToken,
  getRefreshToken,
  getServerUrl,
  clearAuthTokens,
} from 'src/platform/authStorage'
import { resolveWebSocketUrl } from 'src/features/gaming/streaming/gameSocket'

const server = 'https://library.example'
const login = { server, access: 'short', refresh: 'long' }
let store
describe('Android secure server sessions', () => {
  beforeEach(() => {
    localStorage.clear()
    store = {
      readSession: vi.fn().mockResolvedValue({}),
      saveSession: vi.fn().mockResolvedValue(),
      clearSession: vi.fn().mockResolvedValue(),
    }
    vi.stubGlobal('Capacitor', {
      isNativePlatform: () => true,
      getPlatform: () => 'android',
      Plugins: { StreamarrPlayer: store },
    })
  })

  afterEach(async () => {
    await clearAuthTokens()
    vi.unstubAllGlobals()
    localStorage.clear()
  })

  function legacy(address) {
    localStorage.setItem(SERVER_URL_KEY, address)
    localStorage.setItem(ACCESS_TOKEN_KEY, login.access)
    localStorage.setItem(REFRESH_TOKEN_KEY, login.refresh)
  }

  it('moves a legacy login to the Keystore for its exact HTTPS server', async () => {
    legacy(server)
    await restoreNativeSession()
    expect(store.saveSession).toHaveBeenCalledWith(login)
    expect(getRefreshToken()).toBe(login.refresh)
    expect(localStorage.getItem(REFRESH_TOKEN_KEY)).toBeNull()
    expect(localStorage.getItem(ACCESS_TOKEN_KEY)).toBeNull()
    setServerUrl('https://other.example')
    expect(getRefreshToken()).toBeNull()
    store.readSession.mockResolvedValue(login)
    await restoreNativeSession()
    expect(getAccessToken()).toBeNull()
  })

  it('refuses a saved HTTP address before any native read and never migrates its tokens', async () => {
    legacy('http://library.example')
    await restoreNativeSession()
    expect(getServerUrl()).toBe('')
    expect(store.readSession).not.toHaveBeenCalled()
    setServerUrl(server)
    await restoreNativeSession()
    expect(store.saveSession).not.toHaveBeenCalled()
    expect(getAccessToken()).toBeNull()
  })

  it.each([
    'http://localhost',
    'http://library.example',
    'https://name@library.example',
    'https://host?key=value',
  ])('rejects %s without changing the configured address', (address) => {
    setServerUrl(server)
    expect(() => setServerUrl(address)).toThrow()
    expect(getServerUrl()).toBe(server)
  })

  it('rejects insecure absolute signaling endpoints before applying a Link route', () => {
    setServerUrl(server)
    for (const address of [
      'http://example.test/s',
      'ws://library.example/api/coordinator-ws/s',
      '//example.test',
    ]) {
      expect(() => resolveWebSocketUrl(address, 's', true)).toThrow()
    }
    expect(resolveWebSocketUrl('/api/coordinator-ws/s', 's', true)).toBe(
      'wss://library.example/api/coordinator-ws/s',
    )
  })
})
