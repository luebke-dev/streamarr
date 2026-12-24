import { mount, flushPromises } from '@vue/test-utils'
import { beforeEach, it, expect, vi } from 'vitest'
import DownloadersPage from 'src/pages/admin/DownloadersPage.vue'
import DownloaderDialog from 'src/components/admin/DownloaderDialog.vue'
import DownloaderWireGuard from 'src/components/admin/DownloaderWireGuard.vue'
import UsenetProvider from 'src/components/admin/UsenetProvider.vue'

const svc = vi.hoisted(() => ({
  discoverInternalDownloaders: vi.fn(),
  getUsenetProvider: vi.fn(),
  saveUsenetProvider: vi.fn(),
  getDownloaderWireGuard: vi.fn(),
  saveDownloaderWireGuard: vi.fn(),
  checkDownloaderExit: vi.fn(),
  listDownloaders: vi.fn(),
  getDownloaderTypes: vi.fn(),
  createDownloader: vi.fn(),
  updateDownloader: vi.fn(),
  deleteDownloader: vi.fn(),
}))
vi.mock('src/services/acquisitionAdminService', () => svc)
vi.mock('quasar', async (original) => ({
  ...(await original()),
  useQuasar: () => ({ notify: vi.fn() }),
}))
vi.mock('vue-i18n', () => ({ useI18n: () => ({ t: (key) => key, locale: { value: 'en-US' } }) }))
const torrent = {
  type: 'torrent_downloader',
  profile: 'torrent',
  label: 'Streamarr Torrent',
  host: 'http://torrent-downloader:3000',
  detected: true,
  ready: true,
}
const usenet = {
  type: 'usenet_downloader',
  profile: 'usenet',
  label: 'Streamarr Usenet',
  host: 'http://usenet-downloader:3000',
  detected: true,
  ready: true,
}
const account = { host: 'news.example.org', port: 563, tls: true, username: 'test', connections: 8 }
const client = { ...usenet, host: usenet.host + '/', guid: 'registered' }
const remote = { ...usenet, host: 'https://remote.example.org', label: 'Other', guid: 'remote' }

beforeEach(() => {
  vi.resetAllMocks()
  svc.discoverInternalDownloaders.mockResolvedValue([usenet, torrent])
  svc.getUsenetProvider.mockResolvedValue(account)
  svc.getDownloaderWireGuard.mockResolvedValue({
    enabled: false,
    configured: false,
    state: 'direct',
  })
  svc.listDownloaders.mockResolvedValue([client])
  svc.getDownloaderTypes.mockResolvedValue(
    [usenet, torrent].map((row) => ({ domain: row.type, name: row.label })),
  )
})

async function list(embedded = true) {
  const page = mount(DownloadersPage, {
    props: { embedded },
    global: {
      stubs: {
        QPage: { template: '<main><slot /></main>' },
        DownloaderDialog: true,
        ConfirmDeleteDialog: true,
      },
    },
  })
  await flushPromises()
  return page
}

function dialog() {
  return mount(DownloaderDialog, {
    global: {
      stubs: { QDialog: { template: '<div><slot /></div>' } },
    },
  })
}

it.each([usenet, torrent])('adds the detected $label without provider credentials', async (row) => {
  const panel = dialog()
  await panel.vm.open(row)
  await flushPromises()
  expect(
    panel
      .getComponent({ name: 'QSelect' })
      .props('options')
      .map((item) => item.domain),
  ).toEqual([usenet.type, torrent.type])
  expect(panel.find('input[type="password"]').exists()).toBe(false)
  expect(panel.findComponent({ name: 'QToggle' }).exists()).toBe(false)
  await panel.get('form').trigger('submit')
  await flushPromises()
  expect(svc.createDownloader).toHaveBeenCalledWith({
    host: row.host,
    type: row.type,
    label: row.label,
    ssl: false,
    verify_ssl: true,
  })
  expect(panel.emitted('saved')).toHaveLength(1)
  panel.unmount()
})

it('edits a second Streamarr instance and preserves its HTTPS verification setting', async () => {
  const panel = dialog()
  await panel.vm.open({ ...remote, host: remote.host + '/', verify_ssl: false })
  await flushPromises()
  expect(panel.getComponent({ name: 'QSelect' }).props('disable')).toBe(true)
  expect(panel.getComponent({ name: 'QToggle' }).props('modelValue')).toBe(false)
  await panel.get('form').trigger('submit')
  await flushPromises()
  expect(svc.updateDownloader).toHaveBeenCalledWith(remote.guid, {
    host: remote.host,
    type: remote.type,
    label: remote.label,
    ssl: true,
    verify_ssl: false,
  })
  panel.unmount()
})

it('cannot save an obsolete or unavailable type from stale data', async () => {
  const panel = dialog()
  for (const type of ['deluge', 'sabnzbd']) {
    await panel.vm.open({ ...client, type })
    await flushPromises()
    expect(panel.get('button[type="submit"]').element.disabled).toBe(true)
    await panel.get('form').trigger('submit')
    await flushPromises()
  }
  expect(svc.updateDownloader).not.toHaveBeenCalled()
  expect(svc.createDownloader).not.toHaveBeenCalled()
  panel.unmount()
})

it.each([true, false])(
  'lists the configured service once and keeps other hosts of that type (setup %s)',
  async (embedded) => {
    svc.listDownloaders.mockResolvedValue([client, remote])
    const page = await list(embedded)
    expect(page.vm.rows).toHaveLength(3)
    expect(page.findAll('.clients')).toHaveLength(1)
    expect(page.findAll('.service-entry')).toHaveLength(3)
    const [first, second] = page.vm.rows
    expect(first.entry.guid).toBe(client.guid)
    expect(page.vm.status(first.service, first.entry)).toBe('setupGuide.connected')
    expect(page.vm.status(second.service, second.entry)).toBe('setupGuide.detected')
    expect(page.vm.status({ ...torrent, detected: false })).toBe('setupGuide.serviceUnavailable')
    expect(page.vm.status({ ...torrent, ready: false })).toBe('setupGuide.providerSetup')
    expect(page.vm.rows[2].entry.guid).toBe(remote.guid)
    expect(svc.listDownloaders).toHaveBeenCalledTimes(1)
    expect(svc.getUsenetProvider).not.toHaveBeenCalled()
    expect(page.find('table').exists()).toBe(false)
    page.unmount()
  },
)

it('keeps internal entries stable while sorting and searching other clients', async () => {
  svc.listDownloaders.mockResolvedValue([
    client,
    remote,
    { ...remote, host: remote.host + '-2', guid: 'remote2', label: 'Beta' },
  ])
  const page = await list()
  page.vm.sort('label')
  expect(page.vm.rows.map((r) => r.label)).toEqual([
    'Beta',
    'Other',
    'Streamarr Torrent',
    'Streamarr Usenet',
  ])
  page.vm.filter = 'BETA'
  expect([...page.vm.matches]).toEqual(['remote2'])
  page.vm.filter = 'Streamarr'
  expect(page.vm.matches.size).toBe(2)
  expect(page.vm.rows.find((r) => r.provider).entry.guid).toBe('registered')
  page.unmount()
})

it('allows editing stored clients if discovery fails and never offers duplicate adoption on list failure', async () => {
  svc.discoverInternalDownloaders.mockRejectedValueOnce(new Error('offline'))
  const page = await list()
  expect(page.vm.rows[0].entry.guid).toBe('registered')
  svc.listDownloaders.mockRejectedValueOnce(new Error('offline'))
  await page.vm.refreshServices()
  expect(page.vm.configError).toBe(true)
  expect(page.vm.status(torrent)).toBe('adminDownloaders.unknown')
  expect(page.find('.adopt').exists()).toBe(false)
  page.unmount()
})

it('rechecks service availability after removal without changing the provider', async () => {
  const page = await list(false)
  page.vm.confirmDelete(client)
  svc.listDownloaders.mockResolvedValue([])
  await page.vm.performDelete()
  await flushPromises()
  expect(svc.deleteDownloader).toHaveBeenCalledWith(client.guid)
  expect(page.vm.rows[0].entry).toBeNull()
  expect(svc.discoverInternalDownloaders).toHaveBeenCalledTimes(2)
  expect(svc.saveUsenetProvider).not.toHaveBeenCalled()
  page.unmount()
})

it('can keep a saved password for tuning and clears a newly entered password after saving', async () => {
  const page = mount(UsenetProvider)
  await flushPromises()
  const vm = page.vm
  expect(vm.needsPassword).toBe(false)
  expect(vm.form.pipeline_requests).toBe(1)
  vm.form.max_concurrent_jobs = 3
  vm.changeTls(false)
  expect(vm.form.port).toBe(119)
  expect(vm.needsPassword).toBe(true)
  vm.changeTls(true)
  expect(vm.form.port).toBe(563)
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
  expect(page.emitted('saved')).toHaveLength(1)
  page.unmount()
})

it('keeps discovery available when the provider directory is missing and can retry', async () => {
  svc.getUsenetProvider.mockRejectedValueOnce(new Error('unmounted'))
  const page = await list()
  expect(page.vm.rows).toHaveLength(2)
  page.vm.providerOpen = true
  await flushPromises()
  const form = page.findComponent(UsenetProvider)
  expect(form.vm.available).toBe(false)
  await form.vm.refresh()
  expect(form.vm.available).toBe(true)
  page.unmount()
})

it('keeps unsaved credentials on service refresh and clears them when closing the inline editor', async () => {
  const page = await list()
  page.vm.providerOpen = true
  await flushPromises()
  const form = page.findComponent(UsenetProvider)
  form.vm.form.password = 'temporary'
  await page.vm.refreshServices()
  expect(svc.getUsenetProvider).toHaveBeenCalledTimes(1)
  expect(form.vm.form.password).toBe('temporary')
  form.vm.$emit('close')
  await flushPromises()
  expect(page.findComponent(UsenetProvider).exists()).toBe(false)
  page.vm.providerOpen = true
  await flushPromises()
  expect(page.findComponent(UsenetProvider).vm.form.password).toBe('')
  page.unmount()
})

it('matches normalized service addresses but keeps a separate URL path distinct', async () => {
  svc.listDownloaders.mockResolvedValue([
    { ...client, host: 'HTTP://USENET-DOWNLOADER:3000/' },
    { ...remote, host: usenet.host + '/other' },
  ])
  const page = await list(false)
  expect(page.vm.rows.map((r) => r.entry?.guid)).toEqual(['registered', undefined, 'remote'])
  expect(page.vm.rows.filter((r) => r.provider)).toHaveLength(1)
  page.unmount()
})
const connected = {
  enabled: true,
  configured: true,
  state: 'connected',
  endpoint: '198.51.100.10:51820',
  sent_bytes: 4096,
  received_bytes: 105000,
  last_handshake_at: 1700000000,
}

it('keeps WireGuard controls local to each bundled row, including setup', async () => {
  svc.listDownloaders.mockResolvedValue([client, remote])
  const page = await list()
  const panels = page.findAllComponents(DownloaderWireGuard)
  expect(panels).toHaveLength(2)
  expect(panels.map((panel) => panel.props('service').profile)).toEqual(['usenet', 'torrent'])
  expect(svc.checkDownloaderExit).not.toHaveBeenCalled()
  const panel = panels[1]
  await panel.get('button.summary').trigger('click')
  await flushPromises()
  const text = '[Interface]\nPrivateKey = not-for-rendering'
  panel.vm.select({ size: text.length, text: async () => text })
  svc.saveDownloaderWireGuard.mockResolvedValue(connected)
  await panel.vm.save(true)
  expect(svc.saveDownloaderWireGuard).toHaveBeenCalledWith('torrent', {
    enabled: true,
    profile: text,
  })
  expect(panel.vm.file).toBeNull()
  expect(panel.text()).toContain(connected.endpoint)
  expect(page.html()).not.toContain('not-for-rendering')
  expect(panels[0].vm.status.enabled).toBe(false)
  svc.checkDownloaderExit.mockResolvedValue('203.0.113.72')
  await panel.vm.check()
  expect(svc.checkDownloaderExit).toHaveBeenCalledWith('torrent')
  expect(panel.text()).toContain('203.0.113.72')
  page.unmount()
})

it('requires explicit confirmation to switch back to direct, even when offline', async () => {
  svc.getDownloaderWireGuard.mockResolvedValue({ ...connected, state: 'offline' })
  const page = await list(false)
  const panel = page.getComponent(DownloaderWireGuard)
  await panel.get('button.summary').trigger('click')
  await flushPromises()
  expect(panel.text()).toContain('wireguard.waiting')
  await panel.vm.save(false)
  await panel.vm.check()
  expect(svc.checkDownloaderExit).not.toHaveBeenCalled()
  expect(svc.saveDownloaderWireGuard).not.toHaveBeenCalled()
  panel.vm.confirm = 'disable'
  svc.saveDownloaderWireGuard.mockResolvedValue({ ...connected, state: 'direct', enabled: false })
  await panel.vm.save(false)
  expect(svc.saveDownloaderWireGuard).toHaveBeenCalledWith('usenet', {
    enabled: false,
    confirm_direct: true,
    remove: false,
  })
  panel.vm.confirm = 'remove'
  await panel.vm.save(false)
  expect(svc.saveDownloaderWireGuard).toHaveBeenLastCalledWith('usenet', {
    enabled: false,
    confirm_direct: true,
    remove: true,
  })
  page.unmount()
})

it('keeps the active profile and discards local secrets on cancel after an import conflict', async () => {
  svc.getDownloaderWireGuard.mockResolvedValue(connected)
  const page = await list()
  const panel = page.getComponent(DownloaderWireGuard)
  await panel.get('button.summary').trigger('click')
  await flushPromises()
  panel.vm.edit()
  panel.vm.select({ size: 20000 })
  await panel.vm.save(true)
  expect(svc.saveDownloaderWireGuard).not.toHaveBeenCalled()
  panel.vm.select({ size: 3, text: async () => 'abc' })
  svc.saveDownloaderWireGuard.mockRejectedValue({
    response: { data: { detail: 'duplicate_device' } },
  })
  await panel.vm.save(true)
  expect(panel.vm.error).toBe('duplicate_device')
  expect(panel.vm.status).toEqual(connected)
  panel.vm.toggle()
  expect(panel.vm.file).toBeNull()
  page.unmount()
})
