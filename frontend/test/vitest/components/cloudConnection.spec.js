import { mount, flushPromises } from '@vue/test-utils'
import { expect, it, vi } from 'vitest'
import CloudPage from 'src/pages/admin/CloudPage.vue'

const svc = vi.hoisted(() => ({ cloudConnection: vi.fn(), cloudUsage: vi.fn() }))
vi.mock('src/services/cloudService', () => svc)
vi.mock('vue-i18n', () => ({ useI18n: () => ({ t: (key) => key, locale: { value: 'de-DE' } }) }))
vi.mock('quasar', async (original) => ({
  ...(await original()),
  useQuasar: () => ({ dialog: () => ({ onOk: (cb) => cb() }) }),
}))

it('requires confirmation before linking, shows usage and clears it on disconnect', async () => {
  svc.cloudConnection
    .mockResolvedValueOnce({
      configured: true,
      approval: 'proof',
      url: 'https://cloud.example.org/connect',
      fingerprint: 'key',
    })
    .mockResolvedValueOnce({ configured: true, connected: true, relay: false, fingerprint: 'key' })
    .mockResolvedValueOnce({ configured: true, connected: false })
  svc.cloudUsage.mockResolvedValue({
    collecting: false,
    months: [{ month: '2026-12', bytes: 4096, updated: 1 }],
  })
  const wrapper = renderPage()
  await flushPromises()
  expect(svc.cloudUsage).not.toHaveBeenCalled()
  await wrapper.vm.load('activate')
  expect(svc.cloudConnection).toHaveBeenLastCalledWith({ action: 'activate', approval: 'proof' })
  expect(wrapper.get('time').attributes('datetime')).toBe('2026-12')
  expect(wrapper.text()).toContain('cloud.limited')
  expect(wrapper.text()).toContain('cloud.stale')
  wrapper.vm.unlink()
  await flushPromises()
  expect(wrapper.vm.usage).toBeNull()
  wrapper.unmount()
})

function renderPage() {
  return mount(CloudPage, { global: { stubs: { QPage: { template: '<main><slot /></main>' } } } })
}

it('explains setup without trying to sign in or request usage', async () => {
  svc.cloudUsage.mockClear()
  svc.cloudConnection.mockResolvedValueOnce({ configured: false })
  const page = renderPage()
  await flushPromises()
  expect(page.text()).toContain('STREAMARR_CLOUD_URL')
  expect(svc.cloudUsage).not.toHaveBeenCalled()
  page.unmount()
})

it('shows verified account, API measurements and current usage', async () => {
  svc.cloudConnection.mockResolvedValueOnce({
    configured: true,
    connected: true,
    plan: 'pilot',
    email: 'admin@example.org',
    api_ms: 42,
    checked_at: 123,
    relay: true,
  })
  svc.cloudUsage.mockResolvedValueOnce({
    collecting: true,
    months: [{ month: '2026-12', bytes: 4096, updated: 1 }],
  })
  const page = renderPage()
  await flushPromises()
  expect(page.text()).toContain('admin@example.org')
  expect(page.text()).toContain('cloud.pilot')
  expect(page.text()).toContain('42 ms')
  expect(page.text()).toContain('4 KB')
  expect(page.text()).toContain('cloud.connected')
  svc.cloudConnection.mockResolvedValueOnce({ configured: true, offline: true })
  await page.vm.load()
  expect(page.text()).toContain('cloud.offlineLabel')
  expect(page.text()).not.toContain('admin@example.org')
  expect(page.text()).not.toContain('4 KB')
  page.unmount()
})
