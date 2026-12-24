import { afterEach, describe, expect, it, vi } from 'vitest'
import {
  API_CACHE_STORAGE_PREFIX,
  clearApiCacheStorage,
  isQuotaExceededError,
  setLocalStorageItem,
} from 'src/shared/utils/storageQuota'
import {
  saveAuthTokens,
  clearAuthTokens,
  getAccessToken,
  getRefreshToken,
} from 'src/platform/authStorage'

const originalLocalStorage = globalThis.localStorage

function quotaError() {
  const error = new Error('The quota has been exceeded.')
  error.name = 'QuotaExceededError'
  error.code = 22
  return error
}

function installLocalStorage(initial = {}, setItemImpl = null) {
  const store = new Map(Object.entries(initial))
  const storage = {
    get length() {
      return store.size
    },
    key: vi.fn((index) => Array.from(store.keys())[index] ?? null),
    getItem: vi.fn((key) => store.get(String(key)) ?? null),
    setItem: vi.fn((key, value) => {
      if (setItemImpl) return setItemImpl(store, key, value)
      store.set(String(key), String(value))
      return undefined
    }),
    removeItem: vi.fn((key) => {
      store.delete(String(key))
    }),
    clear: vi.fn(() => {
      store.clear()
    }),
  }

  Object.defineProperty(globalThis, 'localStorage', {
    value: storage,
    writable: true,
    configurable: true,
  })

  return { storage, store }
}

afterEach(() => {
  vi.unstubAllGlobals()
  clearAuthTokens()
  Object.defineProperty(globalThis, 'localStorage', {
    value: originalLocalStorage,
    writable: true,
    configurable: true,
  })
  originalLocalStorage.clear()
  vi.restoreAllMocks()
})

describe('isQuotaExceededError', () => {
  it('detects browser storage quota errors', () => {
    expect(isQuotaExceededError(quotaError())).toBe(true)
    expect(isQuotaExceededError(new Error('Network error'))).toBe(false)
  })
})

describe('clearApiCacheStorage', () => {
  it('removes only API cache entries', () => {
    const { store } = installLocalStorage({
      [`${API_CACHE_STORAGE_PREFIX}v2:a`]: 'cached',
      [`${API_CACHE_STORAGE_PREFIX}v1:b`]: 'cached',
      access_token: 'token',
    })

    expect(clearApiCacheStorage()).toBe(2)
    expect(store.has(`${API_CACHE_STORAGE_PREFIX}v2:a`)).toBe(false)
    expect(store.has(`${API_CACHE_STORAGE_PREFIX}v1:b`)).toBe(false)
    expect(store.get('access_token')).toBe('token')
  })
})

describe('setLocalStorageItem', () => {
  it('clears API cache and retries once when quota is exceeded', () => {
    let calls = 0
    const { store, storage } = installLocalStorage(
      {
        [`${API_CACHE_STORAGE_PREFIX}v2:old`]: 'cached',
        unrelated: 'keep',
      },
      (backingStore, key, value) => {
        calls += 1
        if (calls === 1) throw quotaError()
        backingStore.set(String(key), String(value))
      },
    )

    setLocalStorageItem('access_token', 'token')

    expect(storage.setItem).toHaveBeenCalledTimes(2)
    expect(store.has(`${API_CACHE_STORAGE_PREFIX}v2:old`)).toBe(false)
    expect(store.get('unrelated')).toBe('keep')
    expect(store.get('access_token')).toBe('token')
  })

  it('keeps web credentials out of local storage', () => {
    const { storage } = installLocalStorage()
    saveAuthTokens('access', 'refresh')
    expect(getAccessToken()).toBe('access')
    expect(getRefreshToken()).toBeNull()
    expect(storage.setItem).not.toHaveBeenCalled()
  })

  it('keeps native tokens out of Web Storage even under quota pressure', async () => {
    const saveSession = vi.fn().mockResolvedValue()
    vi.stubGlobal('Capacitor', {
      isNativePlatform: () => true,
      getPlatform: () => 'android',
      Plugins: { StreamarrPlayer: { readSession: vi.fn(), saveSession, clearSession: vi.fn() } },
    })
    const { storage } = installLocalStorage(
      { 'streamarr-server-url': 'https://server.example' },
      () => {
        throw quotaError()
      },
    )
    await saveAuthTokens('access', 'refresh')
    expect(saveSession).toHaveBeenCalledWith({
      server: 'https://server.example',
      access: 'access',
      refresh: 'refresh',
    })
    expect(getAccessToken()).toBe('access')
    expect(getRefreshToken()).toBe('refresh')
    expect(storage.setItem).not.toHaveBeenCalled()
  })
})
