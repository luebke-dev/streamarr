import { mount, flushPromises } from '@vue/test-utils'
import { beforeEach, it, expect, vi } from 'vitest'
import InternalDownloaders from 'src/components/admin/InternalDownloaders.vue'

const svc = vi.hoisted(() => ({
  discoverInternalDownloaders: vi.fn(),
  getUsenetProvider: vi.fn(),
  saveUsenetProvider: vi.fn(),
}))
vi.mock('src/services/acquisitionAdminService', () => svc)
vi.mock('quasar', async (original) => ({
  ...(await original()),
  useQuasar: () => ({ notify: vi.fn() }),
}))
vi.mock('vue-i18n', () => ({ useI18n: () => ({ t: (key) => key }) }))
const torrent = {
  type: 'torrent_downloader',
  host: 'http://torrent-downloader:3000',
  detected: true,
  ready: true,
}
const account = { host: 'news.example.org', port: 563, tls: true, username: 'test', connections: 8 }

beforeEach(() => {
  vi.resetAllMocks()
  svc.discoverInternalDownloaders.mockResolvedValue([torrent])
  svc.getUsenetProvider.mockResolvedValue(account)
})

it('shares discovery with setup and recognizes clients even when the table page is filtered', async () => {
  const page = mount(InternalDownloaders, { props: { downloaders: [] } })
  await flushPromises()
  expect(page.vm.status(torrent)).toBe('setupGuide.detected')
  await page.setProps({ downloaders: [{ ...torrent, host: torrent.host + '/' }] })
  expect(page.vm.status(torrent)).toBe('setupGuide.connected')
  expect(page.vm.status({ ...torrent, detected: false })).toBe('setupGuide.serviceUnavailable')
  expect(page.vm.status({ ...torrent, ready: false })).toBe('setupGuide.providerSetup')
  page.unmount()
})

it('can keep a saved password for tuning and clears a newly entered password after saving', async () => {
  const page = mount(InternalDownloaders, { props: { downloaders: [] } })
  await flushPromises()
  const vm = page.vm
  expect(vm.needsPassword).toBe(false)
  expect(vm.form.pipeline_requests).toBe(1)
  vm.form.max_concurrent_jobs = 3
  vm.changeTls(false)
  expect(vm.form.port).toBe(119)
  expect(vm.needsPassword).toBe(true)
  vm.changeTls(true)
  expect(vm.needsPassword).toBe(false)
  vm.form.username = 'changed'
  expect(vm.needsPassword).toBe(true)
  vm.form.password = 'temporary'
  svc.saveUsenetProvider.mockResolvedValue({
    ...account,
    username: 'changed',
    max_concurrent_jobs: 3,
  })
  await vm.save()
  expect(svc.saveUsenetProvider).toHaveBeenCalledWith(
    expect.objectContaining({ max_concurrent_jobs: 3, password: 'temporary' }),
  )
  expect(vm.form.password).toBe('')
  expect(vm.needsPassword).toBe(false)
  expect(vm.saveFailed).toBe(false)
  expect(svc.discoverInternalDownloaders).toHaveBeenCalledTimes(2)
  page.unmount()
})

it('keeps discovery available when the provider directory is missing and can retry', async () => {
  svc.getUsenetProvider.mockRejectedValueOnce(new Error('unmounted'))
  const page = mount(InternalDownloaders, { props: { downloaders: [] } })
  await flushPromises()
  expect(page.vm.services).toEqual([torrent])
  expect(page.vm.available).toBe(false)
  await page.vm.refresh()
  expect(page.vm.available).toBe(true)
  page.unmount()
})
