import { describe, it, expect, vi, beforeEach } from 'vitest'
import { setActivePinia, createPinia } from 'pinia'

const api = vi.hoisted(() => ({
  defaults: { headers: { common: {} } },
  get: vi.fn(),
  post: vi.fn(),
  put: vi.fn(),
  delete: vi.fn(),
}))
vi.mock('src/shared/api/client', () => ({ api }))
vi.mock('src/shared/session/codecSettings', () => ({ syncCodecSettings: vi.fn() }))
vi.mock('src/platform/desktop/session', () => ({
  forgetShellTokens: vi.fn().mockResolvedValue(undefined),
}))

import { useAuthStore } from 'src/shared/session/auth.js'
import { clearAuthTokens, getAccessToken, saveAuthTokens } from 'src/platform/authStorage'

beforeEach(() => {
  setActivePinia(createPinia())
  localStorage.clear()
  clearAuthTokens()
  // Reset the Authorization header mock state
  api.defaults.headers.common = {}
  vi.clearAllMocks()
})

// ─── Initial state ────────────────────────────────────────────────────────────

describe('initial state', () => {
  it('starts unauthenticated with no user', () => {
    const store = useAuthStore()
    expect(store.isAuthenticated).toBe(false)
    expect(store.user).toBeNull()
    expect(store.accessToken).toBeNull()
  })

  it('is not logged in initially', () => {
    const store = useAuthStore()
    expect(store.isLoggedIn).toBe(false)
  })
})

// ─── isLoggedIn computed ──────────────────────────────────────────────────────

describe('isLoggedIn', () => {
  it('is false when authenticated flag is true but user is null', () => {
    const store = useAuthStore()
    store.isAuthenticated = true
    store.user = null
    expect(store.isLoggedIn).toBe(false)
  })

  it('is false when user is set but isAuthenticated is false', () => {
    const store = useAuthStore()
    store.isAuthenticated = false
    store.user = { id: 1 }
    expect(store.isLoggedIn).toBe(false)
  })

  it('is true when both isAuthenticated and user are set', () => {
    const store = useAuthStore()
    store.isAuthenticated = true
    store.user = { id: 1 }
    expect(store.isLoggedIn).toBe(true)
  })
})

// ─── isSuperuser ────────────────────────────────────────────────────

describe('isSuperuser', () => {
  it('returns false when user is null', () => {
    const store = useAuthStore()
    expect(store.isSuperuser).toBe(false)
  })

  it('returns false when is_superuser is false', () => {
    const store = useAuthStore()
    store.user = { is_superuser: false }
    expect(store.isSuperuser).toBe(false)
  })

  it('returns true when user.is_superuser is true', () => {
    const store = useAuthStore()
    store.user = { is_superuser: true }
    expect(store.isSuperuser).toBe(true)
  })
})

// ─── userDisplayName ─────────────────────────────────────────────────────────

describe('userDisplayName', () => {
  it('returns empty string when user is null', () => {
    const store = useAuthStore()
    expect(store.userDisplayName).toBe('')
  })

  it('returns the trimmed full name when first and last name are set', () => {
    const store = useAuthStore()
    store.user = {
      first_name: 'Alice',
      last_name: 'Smith',
      preferred_username: 'asmith',
      email: 'a@b.com',
    }
    expect(store.userDisplayName).toBe('Alice Smith')
  })

  it('falls back to preferred_username when full name is blank', () => {
    const store = useAuthStore()
    store.user = { first_name: '', last_name: '', preferred_username: 'asmith', email: 'a@b.com' }
    expect(store.userDisplayName).toBe('asmith')
  })

  it('falls back to email when both name and username are blank', () => {
    const store = useAuthStore()
    store.user = {
      first_name: '',
      last_name: '',
      preferred_username: '',
      email: 'user@example.com',
    }
    expect(store.userDisplayName).toBe('user@example.com')
  })
})

// ─── Language getters ─────────────────────────────────────────────────────────

describe('language getters', () => {
  it('returns defaults when no user is set', () => {
    const store = useAuthStore()
    expect(store.uiLanguage).toBe('en-US')
    expect(store.audioLanguages).toEqual(['en'])
    expect(store.subtitleLanguage).toBeNull()
  })

  it('returns user language preferences when a user is set', () => {
    const store = useAuthStore()
    store.user = { ui_language: 'de-DE', audio_languages: ['de'], subtitle_language: 'en' }
    expect(store.uiLanguage).toBe('de-DE')
    expect(store.audioLanguages).toEqual(['de'])
    expect(store.subtitleLanguage).toBe('en')
  })
})

// ─── Token management ─────────────────────────────────────────────────────────

describe('saveTokensToStorage', () => {
  it('keeps web access tokens in memory and does not persist credentials', () => {
    const store = useAuthStore()
    store.saveTokensToStorage('access-abc', 'refresh-xyz')
    expect(getAccessToken()).toBe('access-abc')
    expect(localStorage.getItem('access_token')).toBeNull()
    expect(localStorage.getItem('refresh_token')).toBeNull()
  })

  it('updates the store refs', () => {
    const store = useAuthStore()
    store.saveTokensToStorage('access-abc', 'refresh-xyz')
    expect(store.accessToken).toBe('access-abc')
    expect(store.refreshToken).toBe('refresh-xyz')
  })

  it('leaves default headers untouched so the request interceptor uses the current token', () => {
    const store = useAuthStore()
    store.saveTokensToStorage('access-abc', 'refresh-xyz')
    expect(api.defaults.headers.common['Authorization']).toBeUndefined()
    expect(getAccessToken()).toBe('access-abc')
  })
})

describe('loadTokensFromStorage', () => {
  it('loads only the current in-memory access token into the web store', () => {
    saveAuthTokens('stored-access', 'stored-refresh')
    localStorage.setItem('access_token', 'obsolete-access')
    localStorage.setItem('refresh_token', 'obsolete-refresh')
    const store = useAuthStore()
    store.loadTokensFromStorage()
    expect(store.accessToken).toBe('stored-access')
    expect(store.refreshToken).toBeNull()
  })

  it('leaves refs null when localStorage is empty', () => {
    const store = useAuthStore()
    store.loadTokensFromStorage()
    expect(store.accessToken).toBeNull()
    expect(store.refreshToken).toBeNull()
  })
})

describe('clearTokensFromStorage', () => {
  it('removes tokens from localStorage', () => {
    localStorage.setItem('access_token', 'tok')
    localStorage.setItem('refresh_token', 'ref')
    const store = useAuthStore()
    store.clearTokensFromStorage()
    expect(localStorage.getItem('access_token')).toBeNull()
    expect(localStorage.getItem('refresh_token')).toBeNull()
  })

  it('nulls the store refs', () => {
    const store = useAuthStore()
    store.accessToken = 'tok'
    store.refreshToken = 'ref'
    store.clearTokensFromStorage()
    expect(store.accessToken).toBeNull()
    expect(store.refreshToken).toBeNull()
  })

  it('clears the token read by the request interceptor', () => {
    const store = useAuthStore()
    saveAuthTokens('tok', 'ref')
    store.clearTokensFromStorage()
    expect(getAccessToken()).toBeNull()
  })
})

// ─── logout ───────────────────────────────────────────────────────────────────

describe('refresh errors', () => {
  it.each([undefined, 503, 401, 403])(
    'preserves local data unless refresh is denied (%s)',
    async (status) => {
      const store = useAuthStore()
      store.saveTokensToStorage('saved', 'token')
      api.post.mockRejectedValueOnce({ response: status ? { status } : undefined })
      await expect(store.refreshAccessToken()).rejects.toBeDefined()
      expect(store.accessToken).toBe([401, 403].includes(status) ? null : 'saved')
    },
  )
})

describe('logout', () => {
  it('clears authentication state after a successful logout API call', async () => {
    api.post.mockResolvedValueOnce({ data: {} })
    const store = useAuthStore()
    store.isAuthenticated = true
    store.user = { id: 1 }

    await store.logout()

    expect(store.isAuthenticated).toBe(false)
    expect(store.user).toBeNull()
  })

  it('still clears state even when the API call fails', async () => {
    api.post.mockRejectedValueOnce(new Error('Network error'))
    const store = useAuthStore()
    store.isAuthenticated = true
    store.user = { id: 1 }

    await store.logout()

    expect(store.isAuthenticated).toBe(false)
    expect(store.user).toBeNull()
  })

  it('skips the API call when not authenticated', async () => {
    const store = useAuthStore()
    store.isAuthenticated = false

    await store.logout()

    expect(api.post).not.toHaveBeenCalled()
    expect(store.isAuthenticated).toBe(false)
  })
})

// ─── handleLoginCallback ─────────────────────────────────────────────────────

describe('handleLoginCallback', () => {
  it('throws when the URL contains no token params', () => {
    const store = useAuthStore()
    // jsdom/happy-dom default search is empty
    expect(() => store.handleLoginCallback()).toThrow('No tokens found in callback URL')
  })

  it('loads tokens from the URL fragment', async () => {
    api.get.mockResolvedValueOnce({ data: { id: 42 } })
    window.history.pushState({}, '', '/auth/callback#access_token=access&refresh_token=refresh')
    const store = useAuthStore()

    await store.handleLoginCallback()

    expect(getAccessToken()).toBe('access')
    expect(localStorage.getItem('access_token')).toBeNull()
    expect(localStorage.getItem('refresh_token')).toBeNull()
    expect(store.isAuthenticated).toBe(true)
    expect(store.user).toEqual({ id: 42 })
  })
})

// ─── fetchAuthStatus ─────────────────────────────────────────────────────────

describe('fetchAuthStatus', () => {
  it('only offers public registration when explicitly enabled by this server', async () => {
    const store = useAuthStore()
    expect(store.openRegistration).toBe(false)
    api.get.mockResolvedValueOnce({
      data: {
        authenticated: false,
        open_registration: true,
        min_password_length: 14,
        require_password_complexity: false,
      },
    })
    await store.fetchAuthStatus()
    expect(store.openRegistration).toBe(true)
    expect(store.passwordMinLength).toBe(14)
    expect(store.passwordComplexity).toBe(false)
    for (const flag of [undefined, 'true', false]) {
      api.get.mockResolvedValueOnce({ data: { authenticated: false, open_registration: flag } })
      await store.fetchAuthStatus()
      expect(store.openRegistration).toBe(false)
      expect(store.passwordMinLength).toBe(8)
      expect(store.passwordComplexity).toBe(true)
    }
  })

  it('keeps the previous settings if a different server returns a non-API page', async () => {
    const store = useAuthStore()
    store.oidcEnabled = true
    store.openRegistration = true
    api.get.mockResolvedValueOnce({ data: '<html></html>' })
    await expect(store.fetchAuthStatus({ strict: true })).rejects.toThrow()
    expect(store.oidcEnabled).toBe(true)
    expect(store.openRegistration).toBe(true)
    expect(store.isLoading).toBe(false)
  })

  it('sets authenticated state from API response', async () => {
    api.get.mockResolvedValueOnce({
      data: {
        authenticated: true,
        user: { id: 42 },
        oidc_enabled: true,
        local_auth_enabled: false,
        qr_login_enabled: true,
      },
    })
    const store = useAuthStore()

    await store.fetchAuthStatus()

    expect(store.isAuthenticated).toBe(true)
    expect(store.user).toEqual({ id: 42 })
    expect(store.oidcEnabled).toBe(true)
    expect(store.localAuthEnabled).toBe(false)
    expect(store.qrLoginEnabled).toBe(true)
    expect(store.isLoading).toBe(false)
  })

  it('keeps local auth enabled when older status responses omit the field', async () => {
    api.get.mockResolvedValueOnce({
      data: { authenticated: false, user: null, oidc_enabled: false },
    })
    const store = useAuthStore()

    await store.fetchAuthStatus()

    expect(store.oidcEnabled).toBe(false)
    expect(store.localAuthEnabled).toBe(true)
    expect(store.qrLoginEnabled).toBe(false)
  })

  it('marks unauthenticated when the API call fails', async () => {
    api.get.mockRejectedValueOnce(new Error('Server error'))
    const store = useAuthStore()
    store.isAuthenticated = true
    store.qrLoginEnabled = true
    store.openRegistration = true

    await store.fetchAuthStatus()

    expect(store.isAuthenticated).toBe(false)
    expect(store.qrLoginEnabled).toBe(false)
    expect(store.openRegistration).toBe(false)
    expect(store.user).toBeNull()
  })
})

it('never restores a logged-out session when a delayed refresh resolves', async () => {
  const store = useAuthStore()
  store.saveTokensToStorage('old', 'refresh')
  let finish
  api.post.mockReturnValueOnce(new Promise((r) => (finish = r)))
  const pending = store.refreshAccessToken()
  store.clearTokensFromStorage()
  finish({ data: { access_token: 'stale', refresh_token: 'stale' } })
  await expect(pending).rejects.toBeDefined()
  expect(getAccessToken()).toBeFalsy()
  expect(store.accessToken).toBeNull()
})
