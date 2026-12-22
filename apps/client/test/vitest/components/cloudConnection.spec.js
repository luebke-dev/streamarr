import { mount, flushPromises } from '@vue/test-utils'
import { expect, it, vi } from 'vitest'
import LinkSettings from 'src/pages/admin/LinkSettings.vue'

const svc = vi.hoisted(() => ({
  cloudConnection: vi.fn(),
  cloudUsage: vi.fn(),
  cloudBackup: vi.fn(),
  openExternalUrl: vi.fn(),
}))
vi.mock('src/services/cloudService', () => svc)
vi.mock('src/utils/desktopPlatform', () => ({ openExternalUrl: svc.openExternalUrl }))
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
  return mount(LinkSettings)
}

it('opens the configured Link account without a key and refreshes after revocation', async () => {
  const endpoint = 'https://link.example.org'
  svc.cloudConnection
    .mockReset()
    .mockResolvedValueOnce({ configured: true, connected: true, endpoint, plan: 'pilot' })
    .mockResolvedValueOnce({ configured: true, connected: false, endpoint })
  svc.cloudUsage.mockResolvedValueOnce(null)
  const page = renderPage()
  try {
    await flushPromises()
    const manage = page.findAll('button').find((btn) => btn.text().includes('cloud.manageAccount'))
    await manage.trigger('click')
    expect(svc.openExternalUrl).toHaveBeenLastCalledWith(endpoint + '/account')
    window.dispatchEvent(new Event('focus'))
    await flushPromises()
    expect(page.text()).not.toContain('cloud.manageAccount')
    expect(page.text()).toContain('cloud.start')
  } finally {
    page.unmount()
  }
})

it('reuses pairing in setup and leaves relaying, remote access and backups opt-in', async () => {
  const pending = {
    configured: true,
    connected: false,
    fingerprint: 'compare-me',
    url: 'https://link.example.org/connect',
  }
  svc.cloudUsage.mockClear()
  svc.cloudBackup.mockClear()
  svc.cloudConnection
    .mockReset()
    .mockResolvedValueOnce({ configured: true, connected: false })
    .mockResolvedValueOnce(pending)
    .mockResolvedValueOnce({ ...pending, approval: 'proof', email: 'account@example.org' })
    .mockResolvedValueOnce({
      configured: true,
      connected: true,
      plan: 'pilot',
      fingerprint: 'compare-me',
      relay: false,
      remote_enabled: false,
      host: 'sample.example.org',
      gateway: true,
    })
  const page = mount(LinkSettings, { props: { inSetup: true } })
  try {
    await flushPromises()
    expect(page.text()).toContain('setupGuide.linkChoice')
    await page.vm.load('start')
    expect(page.text()).toContain('compare-me')
    window.dispatchEvent(new Event('focus'))
    await flushPromises()
    expect(page.text()).toContain('cloud.confirm')
    await page.vm.load('activate')
    expect(svc.cloudConnection.mock.calls).toEqual([
      [undefined],
      [{ action: 'start', approval: '' }],
      [undefined],
      [{ action: 'activate', approval: 'proof' }],
    ])
    expect(page.text()).toContain('cloud.connected')
    expect(page.text()).toContain('cloud.relay')
    expect(page.text()).toContain('cloud.allowRemote')
    expect(page.text()).not.toContain('cloud.diagnostics')
    expect(page.text()).not.toContain('cloud.manageAccount')
    expect(page.text()).not.toContain('cloud.limited')
    expect(svc.cloudUsage).not.toHaveBeenCalled()
    expect(svc.cloudBackup).not.toHaveBeenCalled()
  } finally {
    page.unmount()
  }
})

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
