import { describe, it, expect, vi, beforeEach } from 'vitest'

// Mock auth store — the guard only reads initialized/isLoggedIn/isSuperuser and
// calls initialize(); a plain mutable object keeps the test free of pinia.
const mockAuthStore = vi.hoisted(() => ({
  initialized: true,
  serverUnavailable: false,
  isLoggedIn: false,
  isSuperuser: false,
  initialize: vi.fn(),
}))

const status = vi.hoisted(() => vi.fn())
vi.mock('src/features/auth/authService', () => ({ getInstallStatus: status }))

const downloads = vi.hoisted(() => [])
vi.mock('src/features/downloads/offlineLibrary', () => ({
  offlineItems: () => downloads,
  offlineItem: (id) => downloads.find((item) => item.guid === id),
}))

vi.mock('src/shared/session/auth', () => ({
  useAuthStore: () => mockAuthStore,
}))

vi.mock('src/shared/utils/logger', () => ({
  logger: { debug: vi.fn(), log: vi.fn(), info: vi.fn(), warn: vi.fn(), error: vi.fn() },
}))

// Replace the real route components (lazy-loaded .vue layouts/pages) with
// stubs while keeping the real path/meta structure the guard evaluates.
vi.mock('src/router/routes', () => {
  const Stub = { template: '<div />' }
  return {
    default: [
      { path: '/install', component: Stub, meta: { requiresAuth: false } },
      { path: '/play/:id', name: 'play', component: Stub, meta: { requiresAuth: true } },
      {
        path: '/auth',
        component: Stub,
        meta: { requiresAuth: false },
        children: [
          { path: 'login', component: Stub, meta: { requiresAuth: false } },
          { path: 'forgot-password', component: Stub, meta: { requiresAuth: false } },
        ],
      },
      {
        path: '/',
        component: Stub,
        meta: { requiresAuth: true },
        children: [
          { path: '', component: Stub, meta: { requiresAuth: true, isHome: true } },
          { path: 'favorites', component: Stub, meta: { requiresAuth: true } },
        ],
      },
      {
        path: '/admin',
        component: Stub,
        meta: { requiresAuth: true, requiresAdmin: true },
        children: [{ path: '', component: Stub }],
      },
    ],
  }
})

// The default export is the (identity-wrapped) router factory from defineRouter.
import createAppRouter from 'src/router/index.js'

function buildRouter() {
  // Force createMemoryHistory inside the factory so no browser history is touched.
  process.env.SERVER = 'true'
  return createAppRouter()
}

beforeEach(() => {
  vi.clearAllMocks()
  status.mockReset().mockResolvedValue({ installed: true })
  mockAuthStore.initialized = true
  downloads.length = 0
  mockAuthStore.serverUnavailable = false
  mockAuthStore.isLoggedIn = false
  mockAuthStore.isSuperuser = false
  mockAuthStore.initialize.mockResolvedValue(undefined)
})

describe('router navigation guard', () => {
  it.each(['/', '/install', '/favorites'])(
    'checks a fresh server just once from %s',
    async (path) => {
      const router = buildRouter()
      status.mockResolvedValue({ installed: false })
      await router.push(path)
      expect(router.currentRoute.value.path).toBe('/install')
      expect(router.currentRoute.value.meta.installStatusFailed).toBe(false)
      expect(status).toHaveBeenCalledTimes(1)
    },
  )

  it('keeps the retry screen open when the installation status is unavailable', async () => {
    const router = buildRouter()
    status.mockRejectedValueOnce(new Error('offline'))
    await router.push('/install')
    expect(router.currentRoute.value.path).toBe('/install')
    expect(router.currentRoute.value.meta.installStatusFailed).toBe(true)
    expect(status).toHaveBeenCalledTimes(1)
  })

  it('rechecks after an outage and first setup, then caches success', async () => {
    const router = buildRouter()
    status.mockRejectedValueOnce(new Error('offline')).mockResolvedValue({ installed: false })
    await router.push('/auth/login')
    expect(router.currentRoute.value.path).toBe('/auth/login')
    await router.push('/favorites')
    expect(router.currentRoute.value.path).toBe('/install')
    status.mockResolvedValue({ installed: true })
    await router.push('/auth/login')
    expect(router.currentRoute.value.path).toBe('/auth/login')
    status.mockClear()
    await router.push('/auth/forgot-password')
    expect(status).not.toHaveBeenCalled()
  })

  it('limits a disconnected server session to home and granted files', async () => {
    const router = buildRouter()
    downloads.push({ guid: 'saved' })
    mockAuthStore.serverUnavailable = true
    await router.push('/admin')
    expect(router.currentRoute.value.path).toBe('/')
    expect(router.currentRoute.value.meta.localOnly).toBe(true)
    await router.push('/play/saved')
    expect(router.currentRoute.value.path).toBe('/play/saved')
    expect(router.currentRoute.value.meta.localOnly).toBe(true)
    await router.push('/play/not-downloaded')
    expect(router.currentRoute.value.path).toBe('/')
    expect(router.currentRoute.value.meta.localOnly).toBe(true)
  })

  it('redirects unauthenticated users on requiresAuth routes to /auth/login with redirect query', async () => {
    const router = buildRouter()

    await router.push('/favorites')

    expect(router.currentRoute.value.path).toBe('/auth/login')
    expect(router.currentRoute.value.query.redirect).toBe('/favorites')
  })

  it('omits the redirect query when the intended destination is the home page', async () => {
    const router = buildRouter()

    await router.push('/')

    expect(router.currentRoute.value.path).toBe('/auth/login')
    expect(router.currentRoute.value.query).toEqual({})
  })

  it('lets authenticated users through on requiresAuth routes', async () => {
    mockAuthStore.isLoggedIn = true
    const router = buildRouter()

    await router.push('/favorites')

    expect(router.currentRoute.value.path).toBe('/favorites')
  })

  it('blocks authenticated non-admin users from requiresAdmin routes', async () => {
    mockAuthStore.isLoggedIn = true
    mockAuthStore.isSuperuser = false
    const router = buildRouter()

    await router.push('/admin')

    expect(router.currentRoute.value.path).toBe('/')
  })

  it('lets admins through on requiresAdmin routes', async () => {
    mockAuthStore.isLoggedIn = true
    mockAuthStore.isSuperuser = true
    const router = buildRouter()

    await router.push('/admin')

    expect(router.currentRoute.value.path).toBe('/admin')
  })

  it('allows public routes without authentication', async () => {
    const router = buildRouter()

    await router.push('/auth/forgot-password')

    expect(router.currentRoute.value.path).toBe('/auth/forgot-password')
  })

  it('redirects already-authenticated users away from the login page', async () => {
    mockAuthStore.isLoggedIn = true
    const router = buildRouter()

    await router.push('/auth/login')

    expect(router.currentRoute.value.path).toBe('/')
  })

  it('initializes the auth store before evaluating a navigation', async () => {
    mockAuthStore.initialized = false
    mockAuthStore.initialize.mockImplementation(async () => {
      mockAuthStore.isLoggedIn = true
    })
    const router = buildRouter()

    await router.push('/favorites')

    expect(mockAuthStore.initialize).toHaveBeenCalled()
    expect(router.currentRoute.value.path).toBe('/favorites')
  })

  it('treats users as unauthenticated when auth initialization fails', async () => {
    mockAuthStore.initialized = false
    mockAuthStore.initialize.mockRejectedValue(new Error('boom'))
    const router = buildRouter()

    await router.push('/favorites')

    expect(router.currentRoute.value.path).toBe('/auth/login')
  })
})
