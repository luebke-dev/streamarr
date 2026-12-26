import { mount, flushPromises, RouterLinkStub } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'
import { ref } from 'vue'
import { createI18n } from 'vue-i18n'
import Admin from 'src/layouts/AdminLayout.vue'
import routes from 'src/router/routes'
import { linkRoute, setServerUrl } from 'src/platform/authStorage'
import de from 'src/i18n/de-DE'

const local = 'https://server.example.test'
const remote = 'https://' + 'b'.repeat(32) + '.link.streamarr.luebke.dev'
const check = vi.hoisted(() => vi.fn())
const http = vi.hoisted(() => ({
  get: vi.fn(),
  interceptors: { response: { use: vi.fn(() => 42), eject: vi.fn() } },
}))
vi.mock('src/shared/api/client', () => ({ api: http }))
const settings = vi.hoisted(() => ({
  fetchSiteName: vi.fn(),
  fetchSubscriptionSettings: vi.fn(),
  getSiteName: 'Streamarr',
  isSubscriptionsEnabled: false,
}))
const route = vi.hoisted(() => ({ path: '/admin', query: {}, meta: {} }))
vi.mock('vue-router', () => ({ useRoute: () => route }))
vi.mock('src/shared/navigation/useCouchMode', () => ({
  useCouchDrawer: () => ({ leftDrawerOpen: ref(false), toggleLeftDrawer: vi.fn() }),
  useCouchMode: () => ({ isSupported: true, active: false }),
}))
vi.mock('src/features/settings/settings', () => ({ useSettingsStore: () => settings }))
vi.mock('src/features/auth/authService', () => ({ getInstallWizard: vi.fn() }))
vi.mock('src/shared/api/linkRouting', async (real) => ({
  ...(await real()),
  refreshServerRoute: check,
}))
vi.mock('src/shared/navigation/DrawerItem.vue', () => ({ default: { template: '<span />' } }))
vi.mock('src/features/account/AccountButton.vue', () => ({ default: { template: '<span />' } }))
vi.mock('src/features/notifications/GlobalBanners.vue', () => ({
  default: { template: '<span />' },
}))
vi.mock('src/features/account/social/FriendRequestBanner.vue', () => ({
  default: { template: '<span />' },
}))
let wrapper
async function render() {
  http.get.mockResolvedValue({ data: { url: remote, administration_enabled: false } })
  const i18n = createI18n({ legacy: false, locale: 'de', messages: { de } })
  wrapper = mount(Admin, {
    global: {
      plugins: [i18n],
      stubs: { RouterLink: RouterLinkStub, RouterView: { template: '<div data-dashboard />' } },
    },
  })
  await flushPromises()
}
afterEach(() => {
  wrapper?.unmount()
  route.path = '/admin'
  route.meta = {}
  linkRoute.value = null
  setServerUrl('')
  check.mockReset()
  http.get.mockReset()
  vi.clearAllMocks()
})
it.each([
  ['/admin/downloaders', {}, 'Downloader'],
  ['/admin/downloaders/', {}, 'Downloader'],
  ['/admin/users/example', { pageTitle: 'adminUserPage.title' }, 'Benutzerdetails'],
])('uses one localized heading in the toolbar at %s', async (path, meta, title) => {
  route.path = path
  route.meta = meta
  setServerUrl(local)
  await render()
  expect(wrapper.get('.admin-header h1').text()).toBe(title)
  expect(wrapper.findAll('h1')).toHaveLength(1)
})

it('keeps user details without separate device or party directories in administration', async () => {
  setServerUrl(local)
  await render()
  const links = wrapper.findAll('.admin-nav [link]').map((item) => item.attributes('link'))
  const pages = routes.find(({ path }) => path === '/admin').children.map(({ path }) => path)
  expect(links).toContain('/admin/users')
  expect(pages).toContain('users/:guid')
  for (const page of ['devices', 'parties']) {
    expect(links).not.toContain('/admin/' + page)
    expect(pages).not.toContain(page)
  }
})

it('omits the couch mode switch from the admin toolbar even on a supported desktop', async () => {
  setServerUrl(local)
  await render()
  const header = wrapper.get('.admin-header')
  expect(header.find('.mdi-menu').exists()).toBe(true)
  expect(header.find('.mdi-sofa-outline, .mdi-sofa').exists()).toBe(false)
})

it('keeps administration off the relay by default and retries a known direct connection', async () => {
  setServerUrl(local)
  linkRoute.value = { local, remote }
  await render()
  expect(wrapper.find('[data-dashboard]').exists()).toBe(false)
  expect(wrapper.get('[role="status"]').text()).toContain('Streamarr Link')
  expect(settings.fetchSubscriptionSettings).not.toHaveBeenCalled()
  expect(check).toHaveBeenCalledTimes(1)
  check.mockImplementationOnce(() => {
    linkRoute.value = null
  })
  await wrapper.get('[role="status"] button').trigger('click')
  await flushPromises()
  expect(wrapper.find('[data-dashboard]').exists()).toBe(true)
  expect(settings.fetchSubscriptionSettings).toHaveBeenCalledTimes(1)
  expect(wrapper.find('[role="status"]').exists()).toBe(false)
})
it('does not make up a local origin if the user entered a Link URL', async () => {
  setServerUrl(remote + '/')
  await render()
  expect(wrapper.find('[data-dashboard]').exists()).toBe(false)
  expect(wrapper.get('[role="status"]').text()).toContain('HTTPS')
  expect(wrapper.get('[role="status"] button').text()).toContain('Zugriff')
  expect(check).not.toHaveBeenCalled()
})
it('reconnects on entry if Wi-Fi is already available without a second network event', async () => {
  setServerUrl(local)
  linkRoute.value = { local, remote }
  check.mockImplementationOnce(() => {
    linkRoute.value = null
  })
  await render()
  expect(check).toHaveBeenCalledTimes(1)
  expect(settings.fetchSubscriptionSettings).toHaveBeenCalledTimes(1)
  expect(wrapper.find('[data-dashboard]').exists()).toBe(true)
})
it('requires a current grant for this exact server and rechecks after revocation', async () => {
  setServerUrl(remote)
  const approved = { data: { url: remote, administration_enabled: true } }
  http.get.mockResolvedValueOnce(approved)
  await render()
  expect(http.get).toHaveBeenCalledWith('/api/system/link-route', { _routeRetry: true })
  expect(wrapper.find('[data-dashboard]').exists()).toBe(true)
  const reject = http.interceptors.response.use.mock.calls[0][1]
  const forbidden = { response: { status: 403 }, config: { url: '/api/system/monitor' } }
  http.get.mockResolvedValueOnce(approved)
  await expect(reject(forbidden)).rejects.toBe(forbidden)
  await flushPromises()
  expect(wrapper.find('[data-dashboard]').exists()).toBe(true)
  expect(settings.fetchSubscriptionSettings).toHaveBeenCalledTimes(1)
  await expect(reject(forbidden)).rejects.toBe(forbidden)
  await flushPromises()
  expect(wrapper.find('[data-dashboard]').exists()).toBe(false)
  http.get.mockResolvedValueOnce({ data: { url: local, administration_enabled: true } })
  await wrapper.get('[role="status"] button').trigger('click')
  await flushPromises()
  expect(wrapper.find('[data-dashboard]').exists()).toBe(false)
  expect(http.interceptors.response.eject).toHaveBeenCalledWith(42)
})
it('shows a retry on a failed check and recovers when the server allows access', async () => {
  setServerUrl(remote)
  http.get.mockRejectedValueOnce(new Error('offline'))
  await render()
  expect(wrapper.find('[data-dashboard]').exists()).toBe(false)
  expect(wrapper.get('[role="status"]').text()).toContain('geprüft')
  http.get.mockResolvedValueOnce({ data: { url: remote, administration_enabled: true } })
  await wrapper.get('[role="status"] button').trigger('click')
  await flushPromises()
  expect(wrapper.find('[data-dashboard]').exists()).toBe(true)
})
it('allows direct HTTPS and hides the dashboard when the connection switches to Link', async () => {
  setServerUrl(local)
  await render()
  expect(wrapper.find('[data-dashboard]').exists()).toBe(true)
  expect(check).not.toHaveBeenCalled()
  linkRoute.value = { local, remote }
  await flushPromises()
  expect(wrapper.find('[data-dashboard]').exists()).toBe(false)
  linkRoute.value = null
  await flushPromises()
  expect(wrapper.find('[data-dashboard]').exists()).toBe(true)
})

it('ignores a grant from a previous server after switching to another tunnel', async () => {
  const second = remote.replace('b'.repeat(32), 'a'.repeat(32))
  const first = Promise.withResolvers()
  setServerUrl(local)
  linkRoute.value = { local, remote }
  http.get.mockReturnValueOnce(first.promise)
  await render()
  expect(wrapper.find('[data-dashboard]').exists()).toBe(false)
  linkRoute.value = { local, remote: second }
  await flushPromises()
  first.resolve({ data: { url: remote, administration_enabled: true } })
  await flushPromises()
  expect(wrapper.find('[data-dashboard]').exists()).toBe(false)
  expect(http.interceptors.response.use).not.toHaveBeenCalled()
})
