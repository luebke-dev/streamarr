import { mount, flushPromises } from '@vue/test-utils'
import { afterEach, beforeEach, it, expect, vi } from 'vitest'
import DownloadersPage from 'src/features/admin/acquisition/downloaders/DownloadersPage.vue'
import EntryList from 'src/shared/components/lists/EntryList.vue'
import DownloaderDialog from 'src/features/admin/acquisition/downloaders/DownloaderDialog.vue'
import DownloaderWireGuard from 'src/features/admin/acquisition/downloaders/DownloaderWireGuard.vue'
import UsenetProvider from 'src/features/admin/acquisition/downloaders/UsenetProvider.vue'

const svc = vi.hoisted(() => ({
  discoverInternalDownloaders: vi.fn(),
  getUsenetProvider: vi.fn(),
  saveUsenetProvider: vi.fn(),
  getDownloaderStatus: vi.fn(),
  setDownloaderPaused: vi.fn(),
  setDownloaderSpeedLimit: vi.fn(),
  saveDownloaderWireGuard: vi.fn(),
  listDownloaders: vi.fn(),
  getDownloaderTypes: vi.fn(),
  createDownloader: vi.fn(),
  updateDownloader: vi.fn(),
  deleteDownloader: vi.fn(),
}))
vi.mock('src/features/admin/acquisition/acquisitionAdminService', () => svc)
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

const readVpn = vi.fn()
function snapshot(wireguard, paused = false) {
  return {
    paused,
    connections: 5,
    speed_limit_kbps: 0,
    counts: {
      active: paused ? 0 : 3,
      paused: paused ? 4 : 1,
      queued: 12,
      completed: 31,
      failed: 2,
      cancelled: 9,
      seeding: 0,
    },
    wireguard,
  }
}

afterEach(() => {
  vi.useRealTimers()
  vi.restoreAllMocks()
})

beforeEach(() => {
  vi.resetAllMocks()
  svc.discoverInternalDownloaders.mockResolvedValue([usenet, torrent])
  svc.getDownloaderStatus.mockImplementation(async (name) => snapshot(await readVpn(name)))
  svc.getUsenetProvider.mockResolvedValue(account)
  readVpn.mockResolvedValue({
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

it('enables YouTube from discovery without a source URL, credentials or a separate approval', async () => {
  const service = {
    profile: 'ytdlp',
    type: 'ytdlp_downloader',
    label: 'Streamarr YouTube',
    host: 'http://ytdlp-downloader:3000',
    detected: true,
    ready: true,
  }
  svc.getDownloaderTypes.mockResolvedValue([
    { domain: service.type, name: service.label, fixed_host: service.host },
  ])
  svc.discoverInternalDownloaders.mockResolvedValue([service])
  svc.listDownloaders.mockResolvedValue([])
  const page = await list(true, true)
  expect(page.text()).toContain(service.label)
  expect(svc.createDownloader).not.toHaveBeenCalled()
  await page.get('.adopt').trigger('click')
  await flushPromises()
  expect(svc.getDownloaderStatus).toHaveBeenCalledWith(service.profile, expect.any(AbortSignal))
  expect(page.find('input[type="url"]').exists()).toBe(false)
  expect(svc.getUsenetProvider).not.toHaveBeenCalled()
  await page.get('form').trigger('submit')
  await flushPromises()
  expect(svc.createDownloader).toHaveBeenCalledWith({
    label: service.label,
    type: service.type,
    host: service.host,
    ssl: false,
    verify_ssl: true,
  })
  page.unmount()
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
    expect(page.findAll('.clients > .service-entry.admin-card')).toHaveLength(3)
    const [first, second] = page.vm.rows
    expect(first.entry.guid).toBe(client.guid)
    expect(page.vm.status(first.service, first.entry)).toBe('')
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

it('does not offer an edit or delete menu for an unavailable unconfigured client', async () => {
  svc.discoverInternalDownloaders.mockResolvedValue([{ ...usenet, detected: false, ready: false }])
  svc.listDownloaders.mockResolvedValue([])
  const page = await list(false)
  expect(page.get('.service-entry').find('button').exists()).toBe(false)
  page.unmount()
})

it('keeps internal entries stable while sorting and searching other clients', async () => {
  svc.listDownloaders.mockResolvedValue([
    client,
    remote,
    { ...remote, host: remote.host + '-2', guid: 'remote2', label: 'Beta' },
  ])
  const page = await list()
  const services = page.getComponent(EntryList)
  services.vm.sort('label')
  await flushPromises()
  const labels = () => page.findAll('.service-name .name').map((item) => item.text())
  expect(labels()).toEqual(['Beta', 'Other', 'Streamarr Torrent', 'Streamarr Usenet'])
  services.vm.filter = 'BETA'
  await flushPromises()
  expect(labels()).toEqual(['Beta'])
  services.vm.filter = 'Streamarr'
  await flushPromises()
  expect(labels()).toEqual(['Streamarr Torrent', 'Streamarr Usenet'])
  expect(page.vm.rows.find((r) => r.service?.profile === 'usenet').entry.guid).toBe('registered')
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
  expect(await vm.apply()).toBe(true)
  expect(svc.saveUsenetProvider).toHaveBeenCalledWith(
    expect.objectContaining({ max_concurrent_jobs: 3, password: 'temporary' }),
  )
  expect(vm.form.password).toBe('')
  expect(vm.needsPassword).toBe(false)
  expect(vm.saveFailed).toBe(false)
  expect(vm.changed).toBe(false)
  page.unmount()
})

it('keeps discovery available when the provider directory is missing and can retry', async () => {
  svc.getUsenetProvider.mockRejectedValueOnce(new Error('unmounted'))
  const page = await list(true, true)
  expect(page.vm.rows).toHaveLength(2)
  await open(page)
  const form = page.findComponent(UsenetProvider)
  expect(form.vm.available).toBe(false)
  await form.vm.refresh()
  expect(form.vm.available).toBe(true)
  page.unmount()
})

it('preserves pending credentials on refresh and discards them on cancel', async () => {
  const page = await list(true, true)
  const panel = await open(page)
  const form = page.findComponent(UsenetProvider)
  form.vm.form.password = 'temporary'
  await page.vm.refreshServices()
  expect(svc.getUsenetProvider).toHaveBeenCalledTimes(1)
  expect(form.vm.form.password).toBe('temporary')
  await panel.get('.q-card__actions button').trigger('click')
  await flushPromises()
  expect(page.findComponent(UsenetProvider).exists()).toBe(false)
  expect(svc.saveUsenetProvider).not.toHaveBeenCalled()
  await open(page)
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
  expect(page.vm.rows.filter((r) => r.service?.profile === 'usenet')).toHaveLength(1)
  page.unmount()
})
const connected = {
  exit_ip: '203.0.113.72',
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
  'shows service metrics for every instance but only configures bundled VPNs (setup %s)',
  async (embedded) => {
    svc.listDownloaders.mockResolvedValue([client, remote])
    readVpn.mockImplementation(async (name) => (name === 'usenet' ? connected : direct))
    const page = await list(embedded, true)
    expect(page.findAll('.vpn-status').map((chip) => chip.text())).toEqual([
      '',
      'VPN · adminDownloaders.wireguard.direct',
      'VPN · adminDownloaders.wireguard.direct',
    ])
    expect(page.findComponent(DownloaderWireGuard).exists()).toBe(false)
    expect(page.get('.vpn-status.connected').attributes('aria-label')).toBe(
      'VPN · adminDownloaders.wireguard.connected',
    )
    expect(page.text()).not.toContain('setupGuide.connected')
    expect(page.text()).toContain(connected.endpoint)
    expect(page.findAll('.vpn-details')).toHaveLength(1)
    expect(svc.getDownloaderStatus).toHaveBeenCalledWith('usenet', expect.any(AbortSignal))
    const panel = await open(page, 2)
    expect(panel.findComponent(DownloaderWireGuard).exists()).toBe(false)
    expect(panel.findComponent(UsenetProvider).exists()).toBe(false)
    expect(svc.getUsenetProvider).not.toHaveBeenCalled()
    expect(readVpn).toHaveBeenCalledTimes(3)
    page.unmount()
  },
)

it('only enables WireGuard on save and protects the service before registering it', async () => {
  const page = await list(true, true)
  await page.get('.adopt').trigger('click')
  await flushPromises()
  const panel = page.getComponent(DownloaderDialog)
  expect(panel.findAll('button[type="submit"]')).toHaveLength(1)
  expect(panel.findComponent(UsenetProvider).exists()).toBe(false)
  expect(svc.getUsenetProvider).not.toHaveBeenCalled()
  await setField(panel.getComponent(DownloaderWireGuard), 'QToggle', true)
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
  await setField(panel.getComponent(DownloaderWireGuard), 'QToggle', true)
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
  await setField(panel.getComponent(DownloaderWireGuard), 'QToggle', true)
  expect(panel.getComponent({ name: 'QFile' }).props('modelValue')).toBeNull()
  page.unmount()
})

it('shows live VPN details only in the overview and keeps them when editing a name', async () => {
  readVpn.mockImplementation(async (name) => (name === 'usenet' ? connected : direct))
  const page = await list(true, true)
  const panel = await open(page)
  expect(page.get('.exit-ip').text()).toBe('203.0.113.72')
  expect(page.get('.vpn-metrics').text()).toContain(connected.endpoint)
  expect(page.get('.vpn-metrics').text()).toContain('102.54 KB / 4 KB')
  expect(panel.text()).not.toContain(connected.endpoint)
  expect(panel.text()).not.toContain('203.0.113.72')
  expect(panel.find('.exit').exists()).toBe(false)
  expect(svc.getDownloaderStatus).toHaveBeenCalledWith('usenet', expect.any(AbortSignal))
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
  readVpn.mockResolvedValue(connected)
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
  expect(svc.saveUsenetProvider).not.toHaveBeenCalled()
  expect(svc.updateDownloader).not.toHaveBeenCalled()
  expect(panel.emitted('saved')).toHaveLength(1)
  page.unmount()
})

it.each([false, true])(
  'requires explicit consent before direct traffic even offline (remove %s)',
  async (remove) => {
    readVpn.mockResolvedValue({ ...connected, state: 'offline' })
    const page = await list(true, true)
    const panel = await open(page)
    expect(page.get('.vpn-details').text()).toContain('wireguard.waiting')
    expect(panel.text()).not.toContain('wireguard.waiting')
    expect(page.find('.exit-ip').exists()).toBe(false)
    await setField(panel.getComponent(DownloaderWireGuard), 'QToggle', false)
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
  readVpn.mockResolvedValue(connected)
  const page = await list(true, true)
  const panel = await open(page)
  await setField(panel, 'QInput', 'News')
  await setField(panel.getComponent(DownloaderWireGuard), 'QToggle', false)
  await setField(panel, 'QCheckbox', true, 1)
  svc.updateDownloader.mockRejectedValueOnce(new Error('offline'))
  await submit(panel)
  expect(svc.updateDownloader).toHaveBeenCalledOnce()
  expect(svc.saveDownloaderWireGuard).not.toHaveBeenCalled()
  expect(panel.emitted('saved')).toBeUndefined()
  page.unmount()
})

it('allows preparing a VPN before NNTP is ready without adopting the downloader', async () => {
  svc.getUsenetProvider.mockResolvedValue(null)
  svc.discoverInternalDownloaders.mockResolvedValue([{ ...usenet, ready: false }])
  svc.listDownloaders.mockResolvedValue([])
  const page = await list(true, true)
  const panel = await open(page)
  await setField(panel.getComponent(DownloaderWireGuard), 'QToggle', true)
  await setField(panel, 'QFile', file())
  svc.saveDownloaderWireGuard.mockResolvedValue(connected)
  await submit(panel)
  expect(svc.saveDownloaderWireGuard).toHaveBeenCalledWith('usenet', { enabled: true, profile })
  expect(svc.saveUsenetProvider).not.toHaveBeenCalled()
  expect(svc.createDownloader).not.toHaveBeenCalled()
  page.unmount()
})

it('retries only the client record when VPN activation worked, ignoring a stale status response', async () => {
  const page = await list(true, true)
  const pending = Promise.withResolvers()
  readVpn.mockReturnValueOnce(pending.promise)
  const panel = await open(page)
  await setField(panel, 'QInput', 'News')
  await setField(panel.getComponent(DownloaderWireGuard), 'QToggle', true)
  await setField(panel, 'QFile', file())
  svc.saveDownloaderWireGuard.mockResolvedValue(connected)
  svc.updateDownloader.mockRejectedValueOnce(new Error('offline')).mockResolvedValue(client)
  await submit(panel)
  expect(panel.emitted('saved')).toBeUndefined()
  pending.resolve(direct)
  await flushPromises()
  expect(page.get('.vpn-metrics').text()).toContain(connected.endpoint)
  expect(panel.getComponent({ name: 'QFile' }).props('modelValue')).toBeNull()
  await submit(panel)
  expect(svc.saveDownloaderWireGuard).toHaveBeenCalledOnce()
  expect(svc.updateDownloader).toHaveBeenCalledTimes(2)
  expect(panel.emitted('saved')).toHaveLength(1)
  page.unmount()
})

it('never registers an unverified service if reading its tunnel state fails', async () => {
  readVpn.mockRejectedValue(new Error('offline'))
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
  readVpn.mockRejectedValue(new Error('offline'))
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
  readVpn.mockResolvedValue(connected)
  const page = await list(true, true)
  const panel = await open(page)
  await setField(panel.getComponent(DownloaderWireGuard), 'QToggle', false)
  await setField(panel, 'QCheckbox', true, 1)
  expect(panel.get('button[type="submit"]').element.disabled).toBe(false)
  await setField(panel, 'QCheckbox', true)
  await submit(panel)
  expect(panel.get('button[type="submit"]').element.disabled).toBe(true)
  expect(svc.saveDownloaderWireGuard).not.toHaveBeenCalled()
  page.unmount()
})

it.each([true, false])(
  'uses one editor and one save for NNTP, WireGuard and the label (setup %s)',
  async (embedded) => {
    svc.getUsenetProvider.mockResolvedValue(null)
    svc.discoverInternalDownloaders.mockResolvedValue([{ ...usenet, ready: false }])
    svc.listDownloaders.mockResolvedValue([])
    svc.saveDownloaderWireGuard.mockResolvedValue(connected)
    svc.saveUsenetProvider.mockResolvedValue(account)
    const page = await list(embedded, true)
    expect(page.findComponent(UsenetProvider).exists()).toBe(false)
    expect(page.find('.provider-toggle').exists()).toBe(false)
    expect(svc.getUsenetProvider).not.toHaveBeenCalled()
    await page.get('.service-entry button').trigger('click')
    await flushPromises()
    const panel = page.getComponent(DownloaderDialog)
    expect(panel.findAll('form')).toHaveLength(1)
    expect(panel.findAll('button[type="submit"]')).toHaveLength(1)
    const provider = panel.getComponent(UsenetProvider)
    expect(provider.vm.expanded).toBe(true)
    const vpn = panel.getComponent(DownloaderWireGuard)
    await setField(panel, 'QInput', 'My news')
    await setField(vpn, 'QToggle', true)
    await setField(vpn, 'QFile', file())
    Object.assign(provider.vm.form, account)
    await submit(panel)
    expect(svc.createDownloader).not.toHaveBeenCalled()
    expect(svc.saveDownloaderWireGuard).not.toHaveBeenCalled()
    expect(svc.saveUsenetProvider).not.toHaveBeenCalled()
    provider.vm.form.password = 'temporary'
    await submit(panel)
    expect(svc.saveDownloaderWireGuard).toHaveBeenCalledBefore(svc.saveUsenetProvider)
    expect(svc.saveUsenetProvider).toHaveBeenCalledBefore(svc.createDownloader)
    expect(svc.saveUsenetProvider).toHaveBeenCalledExactlyOnceWith(
      expect.objectContaining({ ...account, password: 'temporary' }),
    )
    expect(svc.saveDownloaderWireGuard).toHaveBeenCalledExactlyOnceWith('usenet', {
      enabled: true,
      profile,
    })
    expect(svc.createDownloader).toHaveBeenCalledExactlyOnceWith({
      label: 'My news',
      type: usenet.type,
      host: usenet.host,
      ssl: false,
      verify_ssl: true,
    })
    expect(panel.emitted('saved')).toHaveLength(1)
    expect(panel.findComponent(UsenetProvider).exists()).toBe(false)
    page.unmount()
  },
)

it('changes only NNTP limits without sending a password or restarting the VPN', async () => {
  const page = await list(false, true)
  const panel = await open(page)
  const provider = panel.getComponent(UsenetProvider)
  expect(provider.vm.expanded).toBe(false)
  expect(panel.get('button[type="submit"]').element.disabled).toBe(true)
  provider.vm.form.connections = 6
  svc.saveUsenetProvider.mockResolvedValue({ ...account, connections: 6 })
  await submit(panel)
  expect(svc.saveUsenetProvider).toHaveBeenCalledOnce()
  const [settings] = svc.saveUsenetProvider.mock.calls[0]
  expect(settings.connections).toBe(6)
  expect(settings).not.toHaveProperty('password')
  expect(svc.updateDownloader).not.toHaveBeenCalled()
  expect(svc.saveDownloaderWireGuard).not.toHaveBeenCalled()
  page.unmount()
})

it.each([
  ['host', 'other.example.org'],
  ['port', 443],
  ['username', 'someone'],
  ['tls', false],
])(
  'requires a fresh password for a different %s before writing any changes',
  async (key, value) => {
    const page = await list(true, true)
    const panel = await open(page)
    const provider = panel.getComponent(UsenetProvider)
    provider.vm.form[key] = value
    await setField(panel, 'QInput', 'Updated')
    expect(panel.get('button[type="submit"]').element.disabled).toBe(true)
    await submit(panel)
    expect(svc.updateDownloader).not.toHaveBeenCalled()
    expect(svc.saveUsenetProvider).not.toHaveBeenCalled()
    provider.vm.form[key] = account[key]
    await submit(panel)
    expect(svc.updateDownloader).toHaveBeenCalledOnce()
    expect(svc.saveUsenetProvider).not.toHaveBeenCalled()
    page.unmount()
  },
)

it('keeps the existing tunnel until changed NNTP credentials are saved successfully', async () => {
  readVpn.mockResolvedValue(connected)
  svc.saveUsenetProvider.mockRejectedValueOnce(new Error('unavailable')).mockResolvedValue(account)
  svc.saveDownloaderWireGuard.mockResolvedValue(direct)
  const page = await list(false, true)
  const panel = await open(page)
  const vpn = panel.getComponent(DownloaderWireGuard)
  const provider = panel.getComponent(UsenetProvider)
  provider.vm.form.password = 'temporary'
  await setField(vpn, 'QToggle', false)
  await setField(vpn, 'QCheckbox', true, 1)
  await submit(panel)
  expect(provider.vm.saveFailed).toBe(true)
  expect(provider.vm.expanded).toBe(true)
  expect(svc.saveDownloaderWireGuard).not.toHaveBeenCalled()
  expect(panel.emitted('saved')).toBeUndefined()
  await submit(panel)
  expect(svc.saveUsenetProvider).toHaveBeenCalledTimes(2)
  expect(svc.saveDownloaderWireGuard).toHaveBeenCalledOnce()
  expect(svc.updateDownloader).not.toHaveBeenCalled()
  page.unmount()
})

it('does not send credentials or register a service when enabling VPN fails', async () => {
  svc.getUsenetProvider.mockResolvedValue(null)
  svc.discoverInternalDownloaders.mockResolvedValue([{ ...usenet, ready: false }])
  svc.listDownloaders.mockResolvedValue([])
  svc.saveDownloaderWireGuard.mockRejectedValueOnce(new Error('offline'))
  const page = await list(true, true)
  const panel = await open(page)
  Object.assign(panel.getComponent(UsenetProvider).vm.form, account, { password: 'temporary' })
  await setField(panel.getComponent(DownloaderWireGuard), 'QToggle', true)
  await setField(panel, 'QFile', file())
  await submit(panel)
  expect(svc.saveDownloaderWireGuard).toHaveBeenCalledOnce()
  expect(svc.saveUsenetProvider).not.toHaveBeenCalled()
  expect(svc.createDownloader).not.toHaveBeenCalled()
  expect(panel.emitted('saved')).toBeUndefined()
  page.unmount()
})

it('retries only registration after successfully storing a new provider and clears the password', async () => {
  svc.getUsenetProvider.mockResolvedValue(null)
  svc.discoverInternalDownloaders.mockResolvedValue([{ ...usenet, ready: false }])
  svc.listDownloaders.mockResolvedValue([])
  svc.saveUsenetProvider.mockResolvedValue(account)
  svc.createDownloader.mockRejectedValueOnce(new Error('unavailable')).mockResolvedValue(client)
  const page = await list(true, true)
  const panel = await open(page)
  const provider = panel.getComponent(UsenetProvider)
  Object.assign(provider.vm.form, account, { password: 'temporary' })
  await submit(panel)
  expect(provider.vm.form.password).toBe('')
  expect(panel.get('button[type="submit"]').element.disabled).toBe(false)
  await submit(panel)
  expect(svc.saveUsenetProvider).toHaveBeenCalledOnce()
  expect(svc.createDownloader).toHaveBeenCalledTimes(2)
  expect(svc.saveDownloaderWireGuard).not.toHaveBeenCalled()
  expect(panel.findComponent(UsenetProvider).exists()).toBe(false)
  page.unmount()
})

async function monitor() {
  vi.useFakeTimers({ toFake: ['Date', 'setInterval', 'clearInterval'] })
  svc.discoverInternalDownloaders.mockResolvedValue([usenet])
  readVpn.mockResolvedValue(connected)
  return list(false, true)
}

async function tick(seconds) {
  await vi.advanceTimersByTimeAsync(seconds * 1000)
  await flushPromises()
}

it('refreshes service counts and the cached VPN IP together without overlapping requests', async () => {
  const page = await monitor()
  expect(page.get('.exit-ip').text()).toBe('203.0.113.72')
  expect(page.get('.connections strong').text()).toBe('5')
  expect(page.findAll('.job-stats dd').map((node) => node.text())).toEqual([
    '3',
    '12',
    '1',
    '31',
    '2',
    '9',
  ])
  expect(page.find('.recheck').exists()).toBe(false)
  expect(page.get('.floating-add-button').attributes('aria-label')).toBe(
    'adminDownloaders.addDownloader',
  )
  const pending = Promise.withResolvers()
  svc.getDownloaderStatus.mockReturnValueOnce(pending.promise)
  await tick(20)
  expect(svc.getDownloaderStatus).toHaveBeenCalledTimes(2)
  pending.resolve(snapshot({ ...connected, exit_ip: '2001:db8::1' }))
  await flushPromises()
  expect(page.get('.exit-ip').text()).toBe('2001:db8::1')
  readVpn.mockResolvedValueOnce({ ...connected, state: 'offline' })
  await tick(5)
  expect(page.find('.exit-ip').exists()).toBe(false)
  expect(page.text()).not.toContain('2001:db8::1')
  page.unmount()
})

it('does not request the same status again when reloading an unchanged inventory', async () => {
  const page = await monitor()
  await tick(30)
  expect(svc.getDownloaderStatus).toHaveBeenCalledTimes(7)
  await page.vm.refreshServices()
  await flushPromises()
  expect(svc.getDownloaderStatus).toHaveBeenCalledTimes(7)
  page.unmount()
})

it('keeps refreshing Torrent when a Usenet status request is slow', async () => {
  vi.useFakeTimers({ toFake: ['Date', 'setInterval', 'clearInterval'] })
  const pending = Promise.withResolvers()
  svc.getDownloaderStatus.mockImplementation(async (target) =>
    target === 'usenet' ? pending.promise : snapshot(direct),
  )
  svc.listDownloaders.mockResolvedValue([client, { ...torrent, guid: 'second' }])
  const page = await list(false, true)
  await tick(15)
  const calls = svc.getDownloaderStatus.mock.calls.map(([target]) => target)
  expect(calls.filter((target) => target === 'usenet')).toHaveLength(1)
  expect(calls.filter((target) => target === 'torrent')).toHaveLength(4)
  pending.resolve(snapshot(connected))
  await flushPromises()
  expect(page.findAll('.job-stats')).toHaveLength(2)
  page.unmount()
})

it('only changes one registered downloader and keeps the editor separate', async () => {
  let paused = false
  svc.getDownloaderStatus.mockImplementation(async (target) =>
    snapshot(target === 'usenet' ? connected : direct, paused && target === 'usenet'),
  )
  svc.setDownloaderPaused.mockImplementation(async (guid, value) => {
    paused = value
    return { paused }
  })
  svc.listDownloaders.mockResolvedValue([client, { ...torrent, guid: 'second' }])
  const page = await list(false, true)
  const actions = page.findAll('.queue-action')
  expect(actions).toHaveLength(2)
  expect(page.findAll('.service-entry.admin-card')).toHaveLength(2)
  await actions[0].trigger('click')
  await flushPromises()
  expect(svc.setDownloaderPaused).toHaveBeenCalledExactlyOnceWith('registered', true)
  expect(actions[0].text()).toContain('activity.resume')
  expect(actions[1].text()).toContain('activity.pause')
  expect(page.find('.service-state').exists()).toBe(false)
  expect(page.findAll('.job-stats dd')[0].text()).toBe('0')
  await actions[0].trigger('click')
  await flushPromises()
  expect(svc.setDownloaderPaused).toHaveBeenLastCalledWith('registered', false)
  expect(svc.updateDownloader).not.toHaveBeenCalled()
  expect(svc.saveDownloaderWireGuard).not.toHaveBeenCalled()
  const panel = await open(page)
  expect(panel.find('.job-stats').exists()).toBe(false)
  expect(panel.find('.queue-action').exists()).toBe(false)
  page.unmount()
})

it('edits just the selected service, keeps pause state and validates the torrent minimum', async () => {
  const limits = { usenet: 512, torrent: 0 }
  svc.getDownloaderStatus.mockImplementation(async (name) => ({
    ...snapshot(direct, true),
    speed_limit_kbps: limits[name],
  }))
  svc.setDownloaderSpeedLimit.mockImplementation(async (guid, kbps) => {
    limits.torrent = kbps
    return { speed_limit_kbps: kbps }
  })
  svc.listDownloaders.mockResolvedValue([client, { ...torrent, guid: 'second' }])
  const page = await list(false)
  const rates = page.findAll('button.rate')
  expect(rates[0].text()).toContain('512 KiB/s')
  expect(rates[1].text()).toContain('limit.unlimited')
  await rates[1].trigger('click')
  const input = page.get('input[type="number"]')
  for (const invalid of ['', '2', '1.1', '976563', '-1']) {
    await input.setValue(invalid)
    await page.get('form').trigger('submit')
    await flushPromises()
    expect(svc.setDownloaderSpeedLimit).not.toHaveBeenCalled()
  }
  await input.setValue('1024')
  await page.get('form').trigger('submit')
  await flushPromises()
  expect(svc.setDownloaderSpeedLimit).toHaveBeenCalledExactlyOnceWith('second', 1024)
  expect(rates[0].text()).toContain('512 KiB/s')
  expect(rates[1].text()).toContain('1 MiB/s')
  expect(page.findAll('.queue-action')[1].text()).toContain('activity.resume')
  expect(svc.setDownloaderPaused).not.toHaveBeenCalled()
  expect(svc.updateDownloader).not.toHaveBeenCalled()
  await rates[1].trigger('click')
  await page.get('.presets button').trigger('click')
  await page.get('form').trigger('submit')
  await flushPromises()
  expect(svc.setDownloaderSpeedLimit).toHaveBeenLastCalledWith('second', 0)
  page.unmount()
})

it('rejects a mismatched acknowledgement and keeps the editor open for retry', async () => {
  svc.setDownloaderSpeedLimit.mockResolvedValue({ speed_limit_kbps: 0 })
  const page = await list(false)
  await page.get('button.rate').trigger('click')
  await page.get('input[type="number"]').setValue('1')
  await page.get('form').trigger('submit')
  await flushPromises()
  expect(svc.setDownloaderSpeedLimit).toHaveBeenCalledExactlyOnceWith('registered', 1)
  expect(page.get('form').text()).toContain('activity.controlFailed')
  expect(page.get('button.rate').text()).toContain('limit.unlimited')
  page.unmount()
})

it('does not pretend a failed resume worked and honours storage protection', async () => {
  svc.getDownloaderStatus.mockResolvedValue(snapshot(connected, true))
  svc.setDownloaderPaused.mockRejectedValue({ response: { status: 409 } })
  const page = await list(false, true)
  await page.get('.queue-action').trigger('click')
  await flushPromises()
  expect(page.get('.queue-error').text()).toContain('activity.storage')
  expect(page.get('.queue-action').text()).toContain('activity.resume')
  page.unmount()
})

it('ignores a late response from a removed service and stops polling while hidden', async () => {
  const hidden = vi.spyOn(document, 'hidden', 'get').mockReturnValue(false)
  const page = await monitor()
  const pending = Promise.withResolvers()
  svc.getDownloaderStatus.mockReturnValueOnce(pending.promise)
  await tick(5)
  const signal = svc.getDownloaderStatus.mock.calls.at(-1)[1]
  hidden.mockReturnValue(true)
  document.dispatchEvent(new Event('visibilitychange'))
  expect(signal.aborted).toBe(true)
  await tick(60)
  expect(svc.getDownloaderStatus).toHaveBeenCalledTimes(2)
  pending.resolve(snapshot({ ...connected, exit_ip: '203.0.113.10' }))
  await flushPromises()
  expect(page.text()).not.toContain('203.0.113.10')
  hidden.mockReturnValue(false)
  document.dispatchEvent(new Event('visibilitychange'))
  await flushPromises()
  expect(svc.getDownloaderStatus).toHaveBeenCalledTimes(3)
  svc.discoverInternalDownloaders.mockResolvedValue([])
  svc.listDownloaders.mockResolvedValue([])
  await page.vm.refreshServices()
  await flushPromises()
  expect(page.find('.exit-ip').exists()).toBe(false)
  page.unmount()
  await tick(60)
  expect(svc.getDownloaderStatus).toHaveBeenCalledTimes(3)
})
