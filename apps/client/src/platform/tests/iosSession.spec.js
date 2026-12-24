import { beforeEach, afterEach, describe, expect, it, vi } from 'vitest'
import {
  ACCESS_TOKEN_KEY,
  REFRESH_TOKEN_KEY,
  clearAuthTokens,
  getAccessToken,
  getRefreshToken,
  needsServerAddress,
  restoreNativeSession,
  saveAuthTokens,
  setServerUrl,
} from 'src/platform/authStorage'

const server = 'https://streamarr.example'
const record = { server, access: 'first', refresh: 'rotate' }
let store

describe('iOS Keychain session', () => {
  beforeEach(() => {
    localStorage.clear()
    setServerUrl(server)
    store = { read: vi.fn(), save: vi.fn().mockResolvedValue(), clear: vi.fn().mockResolvedValue() }
    vi.stubGlobal('Capacitor', {
      isNativePlatform: () => true,
      getPlatform: () => 'ios',
      Plugins: { StreamarrSession: store },
    })
  })

  afterEach(async () => {
    window.Capacitor.Plugins.StreamarrSession = store
    await clearAuthTokens()
    vi.unstubAllGlobals()
    localStorage.clear()
  })

  it('waits for the selected server instead of contacting the bundled UI at startup', () => {
    localStorage.clear()
    expect(needsServerAddress()).toBe(true)
    setServerUrl(server)
    expect(needsServerAddress()).toBe(false)
    localStorage.clear()
    window.Capacitor.isNativePlatform = () => false
    expect(needsServerAddress()).toBe(false)
  })

  it('only persists in the native store, restores the configured server and forgets on sign-out', async () => {
    await saveAuthTokens('first', 'rotate')
    expect(store.save).toHaveBeenCalledWith(record)
    expect(getAccessToken()).toBe('first')
    expect(localStorage.getItem(ACCESS_TOKEN_KEY)).toBeNull()
    expect(localStorage.getItem(REFRESH_TOKEN_KEY)).toBeNull()
    await clearAuthTokens()
    expect(store.clear).toHaveBeenCalled()
    expect(getRefreshToken()).toBeNull()
    store.read.mockResolvedValue(record)
    await restoreNativeSession()
    expect(getRefreshToken()).toBe('rotate')
    setServerUrl('https://another.example')
    expect(getAccessToken()).toBeNull()
    await restoreNativeSession()
    expect(getRefreshToken()).toBeNull()
  })

  it('does not silently use localStorage when the native plugin is missing', () => {
    window.Capacitor.Plugins = {}
    expect(() => saveAuthTokens('first', 'rotate')).toThrow('Keychain')
    expect(localStorage.getItem(REFRESH_TOKEN_KEY)).toBeNull()
  })

  it('rejects a stale session write which finishes after logout', async () => {
    const saved = saveAuthTokens('first', 'rotate')
    const cleared = clearAuthTokens()
    await expect(saved).rejects.toThrow('superseded')
    await cleared
    expect(getAccessToken()).toBeNull()
  })

  it('ignores a stale restore when the server changes', async () => {
    store.read.mockResolvedValue(record)
    const restoring = restoreNativeSession()
    setServerUrl('https://another.example')
    await restoring
    expect(getAccessToken()).toBeNull()
  })
})
