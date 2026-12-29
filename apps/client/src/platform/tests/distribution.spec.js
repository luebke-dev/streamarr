import { afterEach, describe, expect, it, vi } from 'vitest'

const api = vi.hoisted(() => ({ get: vi.fn(), put: vi.fn() }))
vi.mock('src/shared/api/client', () => ({ api }))

function paths(routes) {
  return routes.flatMap((route) => [route.path, ...paths(route.children ?? [])])
}

async function loadClient(distribution) {
  vi.stubEnv('STREAMARR_DISTRIBUTION', distribution)
  const { createPinia, setActivePinia } = await import('pinia')
  setActivePinia(createPinia())
  const { useSettingsStore } = await import('src/features/settings/settings')
  const { default: routes } = await import('src/router/routes')
  const settings = useSettingsStore()
  settings.subscriptionsEnabled = true
  return { settings, available: paths(routes) }
}

describe('Android distribution', () => {
  afterEach(() => {
    vi.unstubAllEnvs()
    vi.clearAllMocks()
    vi.resetModules()
  })

  it('omits checkout and subscription administration on Play for every server', async () => {
    const { settings, available } = await loadClient('play')
    expect(available).toContain('/play/:id')
    expect(available).not.toContain('/membership')
    expect(available).not.toContain('vouchers')
    expect(available.some((path) => path.startsWith('packages'))).toBe(false)
    expect(settings.isSubscriptionsEnabled).toBe(false)
    expect(await settings.fetchSubscriptionSettings()).toBe(false)
    expect(await settings.updateSubscriptionSettings(true)).toBe(false)
    expect(api.get).not.toHaveBeenCalled()
    expect(api.put).not.toHaveBeenCalled()
  })

  it('retains the server setting and billing routes for standard installations', async () => {
    const { settings, available } = await loadClient('standard')
    expect(settings.isSubscriptionsEnabled).toBe(true)
    expect(available).toEqual(expect.arrayContaining(['/membership', 'packages', 'vouchers']))
  })
})
