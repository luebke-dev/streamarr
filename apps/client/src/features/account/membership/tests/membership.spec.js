import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { usePlanManagement } from '../usePlanManagement'
import { getStripe } from '../stripe'
import PaymentMethodDialog from '../PaymentMethodDialog.vue'

const mocks = vi.hoisted(() => ({
  auth: { isSuperuser: false },
  server: 'one',
  get: vi.fn(),
  post: vi.fn(),
  loadStripe: vi.fn(),
  notify: vi.fn(),
}))
vi.mock('vue-i18n', () => ({ useI18n: () => ({ t: (key) => key }) }))
vi.mock('quasar', async (original) => ({
  ...(await original()),
  useQuasar: () => ({ notify: mocks.notify }),
}))
vi.mock('src/shared/api/client', () => ({ api: { get: mocks.get, post: mocks.post } }))
vi.mock('src/shared/session/auth', () => ({ useAuthStore: () => mocks.auth }))
vi.mock('src/platform/authStorage', () => ({ getConfiguredServerUrl: () => mocks.server }))
vi.mock('@stripe/stripe-js/pure', () => ({ loadStripe: mocks.loadStripe }))

beforeEach(() => {
  vi.resetAllMocks()
  mocks.auth.isSuperuser = false
  mocks.server = 'one'
  mocks.get.mockImplementation(async (path, options) => {
    switch (path) {
      case '/api/subscriptions/packages':
        return { data: [{ guid: 'plan', group_id: 'target', price_cents: 500 }] }
      case '/api/subscriptions/my-subscription':
        return { data: { package_id: 'plan', status: 'active' } }
      case '/api/subscriptions/payment-methods':
        throw Object.assign(new Error(), { response: { status: 501 } })
      case '/api/groups':
        return {
          data:
            options.params.skip === 0
              ? Array.from({ length: 100 }, (_, guid) => ({ guid }))
              : [{ guid: 'target', allow_downloads: true }],
        }
      case '/api/subscriptions/stripe-config':
        return { data: { publishable_key: mocks.server } }
      default:
        throw new Error('Unexpected request')
    }
  })
})

describe('membership data', () => {
  it('does not request the admin directory for regular members', async () => {
    const membership = usePlanManagement()
    await membership.refresh()
    expect(mocks.get).toHaveBeenCalledTimes(3)
    expect(membership.currentPlan.value).toMatchObject({ status: 'active', features: [] })
    expect(membership.paymentMethod.value).toBeNull()
    expect(mocks.notify).not.toHaveBeenCalled()
  })

  it('uses the paginated group reader for admins, also for the current plan', async () => {
    mocks.auth.isSuperuser = true
    const membership = usePlanManagement()
    await membership.refresh()
    const pages = mocks.get.mock.calls.filter(([url]) => url === '/api/groups')
    expect(pages.map(([, options]) => options.params)).toEqual([
      { limit: 100, skip: 0 },
      { limit: 100, skip: 100 },
    ])
    expect(membership.currentPlan.value.features).toEqual(['membership.featureDownloads'])
    expect(membership.availablePlans.value[0].features).toEqual(
      membership.currentPlan.value.features,
    )
  })
})

describe('server-specific payment settings', () => {
  it('coalesces reads and ignores a late response from the previous server', async () => {
    let finish
    mocks.get.mockReturnValueOnce(
      new Promise((resolve) => {
        finish = resolve
      }),
    )
    mocks.loadStripe.mockResolvedValue({ server: 'two' })
    const a = getStripe()
    const b = getStripe()
    mocks.server = 'two'
    const next = getStripe()
    finish({ data: { publishable_key: 'one' } })
    expect(await Promise.all([a, b, next])).toEqual([null, null, { server: 'two' }])
    expect(mocks.get).toHaveBeenCalledTimes(2)
    expect(mocks.loadStripe).toHaveBeenCalledExactlyOnceWith('two')
  })

  it('keeps the SDK unloaded for a disabled configuration and retries after a failure', async () => {
    mocks.get
      .mockRejectedValueOnce({ response: { status: 404 } })
      .mockRejectedValueOnce(new Error('offline'))
    expect(await getStripe()).toBeNull()
    await expect(getStripe()).rejects.toThrow('offline')
    expect(mocks.loadStripe).not.toHaveBeenCalled()
    mocks.loadStripe.mockResolvedValue('ready')
    expect(await getStripe()).toBe('ready')
  })

  it('mounts the card after loading and disposes it when the dialog unmounts', async () => {
    const card = { mount: vi.fn(), on: vi.fn(), unmount: vi.fn(), destroy: vi.fn() }
    mocks.loadStripe.mockResolvedValue({ elements: () => ({ create: () => card }) })
    mocks.post.mockResolvedValue({ data: { client_secret: 'test' } })
    const wrapper = mount(PaymentMethodDialog, {
      props: { modelValue: true },
      global: {
        mocks: { $t: (key) => key },
        stubs: { QDialog: { template: '<div><slot /></div>' } },
      },
    })
    await vi.waitFor(() => expect(card.mount).toHaveBeenCalledTimes(1))
    expect(card.mount.mock.calls[0][0]).toBeInstanceOf(HTMLElement)
    wrapper.unmount()
    await flushPromises()
    expect(card.destroy).toHaveBeenCalledTimes(1)
  })
})
