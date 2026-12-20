import { mount, flushPromises } from '@vue/test-utils'
import { expect, it, vi } from 'vitest'
import CloudPage from 'src/pages/admin/CloudPage.vue'

const svc = vi.hoisted(() => ({
  cloudConnection: vi.fn(),
  cloudUsage: vi.fn(),
  cloudBackup: vi.fn(),
}))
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

it('shows the linked host and requests a database archive only after confirmation', async () => {
  svc.cloudConnection.mockResolvedValue({
    configured: true,
    connected: true,
    host: 'sample.home.test',
    gateway: true,
    remote_enabled: true,
    remote_online: true,
    backups: true,
  })
  svc.cloudUsage.mockResolvedValue({ collecting: true, months: [] })
  svc.cloudBackup.mockResolvedValue({ items: [] })
  const page = renderPage()
  await flushPromises()
  expect(page.get('a[href="https://sample.home.test"]').exists()).toBe(true)
  expect(svc.cloudBackup).toHaveBeenCalledWith({ action: 'list', id: undefined })
  const key = 'A'.repeat(43)
  await page.get('input[type="password"]').setValue(key)
  await flushPromises()
  const button = page.findAll('button').find((b) => b.text().includes('cloud.create'))
  expect(button.attributes('disabled')).toBeUndefined()
  await button.trigger('click')
  await flushPromises()
  expect(svc.cloudBackup).toHaveBeenCalledWith({ action: 'create', key, id: undefined })
  expect(page.get('input[type="password"]').element.value).toBe('')
  page.unmount()
})

it('shows subscription management for a paired household without an active plan', async () => {
  svc.cloudConnection.mockResolvedValue({
    configured: true,
    connected: true,
    plan: 'inactive',
    billing_url: 'https://api.streamarr.luebke.dev/billing',
    backups: false,
  })
  svc.cloudBackup.mockResolvedValue({ items: [] })
  const page = renderPage()
  await flushPromises()
  expect(page.text()).toContain('cloud.inactive')
  expect(page.text()).toContain('cloud.billing')
  expect(page.text()).not.toContain('cloud.create')
  page.unmount()
})
