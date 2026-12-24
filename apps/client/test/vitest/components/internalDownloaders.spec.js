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
  svc.createDownloader.mockResolvedValue({ guid: 'new-client' })
  svc.getDownloaderTypes.mockResolvedValue(
    [usenet, torrent].map((row) => ({ domain: row.type, name: row.label })),
  )
})

async function list(embedded = true, withEditor = false) {
  const page = mount(DownloadersPage, {
    props: { embedded },
    global: {
      stubs: {
        QPage: { template: '<main><slot /></main>' },
        DownloaderDialog: !withEditor,
        QDialog: { props: ['modelValue'], template: '<div v-if="modelValue"><slot /></div>' },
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

const direct = { enabled: false, configured: false, state: 'direct' }
const profile = '[Interface]\nPrivateKey = not-for-rendering'
const file = () => ({ size: profile.length, text: vi.fn().mockResolvedValue(profile) })

async function open(page, row = 0) {
  page.vm.edit(page.vm.rows[row])
  await flushPromises()
  return page.getComponent(DownloaderDialog)
}
async function setField(panel, component, value, index = 0) {
  panel.findAllComponents({ name: component })[index].vm.$emit('update:modelValue', value)
  await flushPromises()
}
async function submit(panel) {
  await panel.get('form').trigger('submit')
  await flushPromises()
}

it.each([true, false])(
  'shows only VPN status for built-in downloaders (setup %s)',
  async (embedded) => {
    svc.listDownloaders.mockResolvedValue([client, remote])
    svc.getDownloaderWireGuard.mockImplementation(async (name) =>
      name === 'torrent' ? direct : connected,
    )
    const page = await list(embedded, true)
    expect(page.findAll('.vpn-status').map((chip) => chip.text())).toEqual([
      'VPN · adminDownloaders.wireguard.connected',
      'VPN · adminDownloaders.wireguard.direct',
    ])
    expect(page.findComponent(DownloaderWireGuard).exists()).toBe(false)
    expect(page.text()).not.toContain(connected.endpoint)
    expect(svc.checkDownloaderExit).not.toHaveBeenCalled()
    const panel = await open(page, 2)
    expect(panel.findComponent(DownloaderWireGuard).exists()).toBe(false)
    expect(svc.getDownloaderWireGuard).toHaveBeenCalledTimes(2)
    page.unmount()
  },
)

it('only enables WireGuard on save and protects the service before registering it', async () => {
  const page = await list(true, true)
  await page.get('.adopt').trigger('click')
  await flushPromises()
  const panel = page.getComponent(DownloaderDialog)
  expect(panel.findAll('button[type="submit"]')).toHaveLength(1)
  await setField(panel, 'QToggle', true)
  await submit(panel)
  expect(svc.createDownloader).not.toHaveBeenCalled()
  const picked = file()
  await setField(panel, 'QFile', picked)
  expect(picked.text).not.toHaveBeenCalled()
  expect(svc.saveDownloaderWireGuard).not.toHaveBeenCalled()
  svc.saveDownloaderWireGuard.mockResolvedValue(connected)
  await submit(panel)
  expect(svc.saveDownloaderWireGuard).toHaveBeenCalledWith('torrent', { enabled: true, profile })
  expect(svc.saveDownloaderWireGuard.mock.invocationCallOrder[0]).toBeLessThan(
    svc.createDownloader.mock.invocationCallOrder[0],
  )
  expect(svc.createDownloader).toHaveBeenCalledWith({
    host: torrent.host,
    type: torrent.type,
    label: torrent.label,
    ssl: false,
    verify_ssl: true,
  })
  expect(page.html()).not.toContain('not-for-rendering')
  page.unmount()
})

it('does not register an unprotected service after an import conflict, and discards the file on cancel', async () => {
  const page = await list(true, true)
  let panel = await open(page, 1)
  await setField(panel, 'QToggle', true)
  await setField(panel, 'QFile', { size: 20000 })
  await submit(panel)
  expect(svc.saveDownloaderWireGuard).not.toHaveBeenCalled()
  await setField(panel, 'QFile', file())
  svc.saveDownloaderWireGuard.mockRejectedValue({
    response: { data: { detail: 'duplicate_device' } },
  })
  await submit(panel)
  expect(panel.text()).toContain('wireguard.duplicate_device')
  expect(svc.createDownloader).not.toHaveBeenCalled()
  expect(panel.html()).not.toContain('not-for-rendering')
  await panel.get('.q-card__actions button').trigger('click')
  await flushPromises()
  expect(page.findComponent(DownloaderWireGuard).exists()).toBe(false)
  panel = await open(page, 1)
  await setField(panel, 'QToggle', true)
  expect(panel.getComponent({ name: 'QFile' }).props('modelValue')).toBeNull()
  page.unmount()
})

it('leaves the live tunnel untouched when editing a name and only checks the exit IP on request', async () => {
  svc.getDownloaderWireGuard.mockResolvedValue(connected)
  const page = await list(true, true)
  const panel = await open(page)
  expect(panel.text()).toContain(connected.endpoint)
  svc.checkDownloaderExit.mockResolvedValue('203.0.113.72')
  await panel.get('.exit button').trigger('click')
  await flushPromises()
  expect(svc.checkDownloaderExit).toHaveBeenCalledWith('usenet')
  expect(panel.text()).toContain('203.0.113.72')
  await setField(panel, 'QInput', 'News')
  await submit(panel)
  expect(svc.updateDownloader).toHaveBeenCalledWith(client.guid, {
    label: 'News',
    host: usenet.host,
    type: usenet.type,
    ssl: false,
    verify_ssl: true,
  })
  expect(svc.saveDownloaderWireGuard).not.toHaveBeenCalled()
  page.unmount()
})

it('replaces a profile without rewriting the client record, and keeps the editor open while busy', async () => {
  svc.getDownloaderWireGuard.mockResolvedValue(connected)
  const page = await list(true, true)
  const panel = await open(page)
  await setField(panel, 'QFile', file())
  svc.saveDownloaderWireGuard
    .mockRejectedValueOnce({ response: { data: { detail: 'busy' } } })
    .mockResolvedValue(connected)
  await submit(panel)
  expect(panel.text()).toContain('wireguard.busy')
  await submit(panel)
  expect(svc.saveDownloaderWireGuard).toHaveBeenCalledWith('usenet', { enabled: true, profile })
  expect(svc.updateDownloader).not.toHaveBeenCalled()
  expect(panel.emitted('saved')).toHaveLength(1)
  page.unmount()
})

it.each([false, true])(
  'requires explicit consent before direct traffic even offline (remove %s)',
  async (remove) => {
    svc.getDownloaderWireGuard.mockResolvedValue({ ...connected, state: 'offline' })
    const page = await list(true, true)
    const panel = await open(page)
    expect(panel.text()).toContain('wireguard.waiting')
    await setField(panel, 'QToggle', false)
    if (remove) await setField(panel, 'QCheckbox', true)
    await submit(panel)
    expect(svc.saveDownloaderWireGuard).not.toHaveBeenCalled()
    await setField(panel, 'QCheckbox', true, 1)
    expect(svc.saveDownloaderWireGuard).not.toHaveBeenCalled()
    svc.saveDownloaderWireGuard.mockResolvedValue({ ...direct, configured: !remove })
    await submit(panel)
    expect(svc.saveDownloaderWireGuard).toHaveBeenCalledWith('usenet', {
      enabled: false,
      confirm_direct: true,
      remove,
    })
    page.unmount()
  },
)

it('keeps VPN protection active when saving the downloader fails', async () => {
  svc.getDownloaderWireGuard.mockResolvedValue(connected)
  const page = await list(true, true)
  const panel = await open(page)
  await setField(panel, 'QInput', 'News')
  await setField(panel, 'QToggle', false)
  await setField(panel, 'QCheckbox', true, 1)
  svc.updateDownloader.mockRejectedValueOnce(new Error('offline'))
  await submit(panel)
  expect(svc.updateDownloader).toHaveBeenCalledOnce()
  expect(svc.saveDownloaderWireGuard).not.toHaveBeenCalled()
  expect(panel.emitted('saved')).toBeUndefined()
  page.unmount()
})

it('allows preparing a VPN before NNTP is ready without adopting the downloader', async () => {
  svc.discoverInternalDownloaders.mockResolvedValue([{ ...usenet, ready: false }])
  svc.listDownloaders.mockResolvedValue([])
  const page = await list(true, true)
  const panel = await open(page)
  await setField(panel, 'QToggle', true)
  await setField(panel, 'QFile', file())
  svc.saveDownloaderWireGuard.mockResolvedValue(connected)
  await submit(panel)
  expect(svc.saveDownloaderWireGuard).toHaveBeenCalledWith('usenet', { enabled: true, profile })
  expect(svc.createDownloader).not.toHaveBeenCalled()
  page.unmount()
})

it('retries only the client record when VPN activation worked, ignoring a stale status response', async () => {
  const page = await list(true, true)
  const pending = Promise.withResolvers()
  svc.getDownloaderWireGuard.mockReturnValueOnce(pending.promise)
  const panel = await open(page)
  await setField(panel, 'QInput', 'News')
  await setField(panel, 'QToggle', true)
  await setField(panel, 'QFile', file())
  svc.saveDownloaderWireGuard.mockResolvedValue(connected)
  svc.updateDownloader.mockRejectedValueOnce(new Error('offline')).mockResolvedValue(client)
  await submit(panel)
  expect(panel.emitted('saved')).toBeUndefined()
  pending.resolve(direct)
  await flushPromises()
  expect(panel.text()).toContain(connected.endpoint)
  expect(panel.getComponent({ name: 'QFile' }).props('modelValue')).toBeNull()
  await submit(panel)
  expect(svc.saveDownloaderWireGuard).toHaveBeenCalledOnce()
  expect(svc.updateDownloader).toHaveBeenCalledTimes(2)
  expect(panel.emitted('saved')).toHaveLength(1)
  page.unmount()
})

it('never registers an unverified service if reading its tunnel state fails', async () => {
  svc.getDownloaderWireGuard.mockRejectedValue(new Error('offline'))
  const page = await list(true, true)
  const panel = await open(page, 1)
  expect(panel.text()).toContain('wireguard.loadFailed')
  expect(panel.get('button[type="submit"]').element.disabled).toBe(true)
  await submit(panel)
  expect(svc.createDownloader).not.toHaveBeenCalled()
  expect(svc.saveDownloaderWireGuard).not.toHaveBeenCalled()
  page.unmount()
})

it('can rename a registered service when VPN status is unavailable without changing its policy', async () => {
  svc.getDownloaderWireGuard.mockRejectedValue(new Error('offline'))
  const page = await list(true, true)
  const panel = await open(page)
  await setField(panel, 'QInput', 'News')
  await submit(panel)
  expect(svc.updateDownloader).toHaveBeenCalledWith(
    client.guid,
    expect.objectContaining({ label: 'News' }),
  )
  expect(svc.saveDownloaderWireGuard).not.toHaveBeenCalled()
  page.unmount()
})

it('requires fresh confirmation after changing the decision to remove the saved profile', async () => {
  svc.getDownloaderWireGuard.mockResolvedValue(connected)
  const page = await list(true, true)
  const panel = await open(page)
  await setField(panel, 'QToggle', false)
  await setField(panel, 'QCheckbox', true, 1)
  expect(panel.get('button[type="submit"]').element.disabled).toBe(false)
  await setField(panel, 'QCheckbox', true)
  await submit(panel)
  expect(panel.get('button[type="submit"]').element.disabled).toBe(true)
  expect(svc.saveDownloaderWireGuard).not.toHaveBeenCalled()
  page.unmount()
})
