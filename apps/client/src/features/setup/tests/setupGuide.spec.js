import { mount, flushPromises } from '@vue/test-utils'
import { reactive, ref } from 'vue'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import Install from 'src/features/setup/InstallPage.vue'
import Setup from 'src/features/setup/SetupPage.vue'
import Scan from 'src/features/setup/SetupScan.vue'
import LibraryEmptyState from 'src/features/library/LibraryEmptyState.vue'

const svc = vi.hoisted(() =>
  Object.fromEntries(
    [
      'getInstallStatus',
      'getInstallWizard',
      'cloudConnection',
      'cloudUsage',
      'cloudBackup',
      'completeInstallWizard',
      'setupInstall',
      'localLogin',
      'listLibraries',
      'updateSystemSettings',
      'getTranscodingSettings',
      'saveLibraryConfig',
      'saveTranscodingSettings',
      'runTask',
      'getTaskRun',
      'listMediaItems',
      'fetchAvailableLibraries',
      'invalidateApiCache',
      'push',
      'replace',
    ].map((name) => [name, vi.fn()]),
  ),
)
const route = reactive({ query: {}, meta: {} })
vi.mock('vue-router', () => ({
  useRouter: () => svc,
  useRoute: () => route,
  onBeforeRouteUpdate: (guard) => {
    svc.stepGuard = guard
  },
}))
vi.mock('vue-i18n', () => ({ useI18n: () => ({ t: (key) => key, locale: ref('en-US') }) }))
vi.mock('src/shared/session/auth', () => ({ useAuthStore: () => svc }))
vi.mock('src/features/settings/settings', () => ({ useSettingsStore: () => svc }))
vi.mock('src/shared/api/responseCache', () => svc)
vi.mock('src/features/auth/authService', () => svc)
vi.mock('src/features/admin/link/cloudService', () => svc)
vi.mock('src/features/admin/libraries/libraryAdminService', () => svc)
vi.mock('src/features/admin/system/systemAdminService', () => svc)
vi.mock('src/features/admin/acquisition/acquisitionAdminService', () => svc)
vi.mock('src/features/library/mediaApi', () => svc)
const global = {
  mocks: { $t: (key) => key },
  stubs: {
    QPage: { template: '<div><slot /></div>' },
    QItem: { props: ['to'], template: '<div :data-target="to?.path"><slot /></div>' },
    QBtn: { props: ['label', 'to'], template: '<button :data-to="to">{{label}}</button>' },
    QStepper: { template: '<div><slot /></div>' },
    QStep: { template: '<div><slot /></div>' },
    QStepperNavigation: { template: '<div><slot /></div>' },
  },
}
let wrapper
async function render(component, props = {}) {
  wrapper = mount(component, { global, props })
  await flushPromises()
  return wrapper.vm
}
beforeEach(() => {
  vi.resetAllMocks()
  route.query = {}
  route.meta = {}
  svc.publicUrl = ''
  svc.isSuperuser = true
  svc.availableLibrariesLoaded = true
  svc.availableLibraries = [
    { guid: 'local', type: 'MOVIES', enabled: true, path: '/library/movies' },
  ]
  svc.availableLibrariesError = null
  svc.getInstallStatus.mockResolvedValue({ installed: false })
  svc.getInstallWizard.mockResolvedValue({ steps: [], completed: false })
  svc.listLibraries.mockResolvedValue([{ guid: 'id', type: 'MOVIES', enabled: true }])
  svc.updateSystemSettings.mockImplementation(async ({ app_url }) => {
    svc.publicUrl = app_url
  })
  svc.getTranscodingSettings.mockResolvedValue({ enabled: false })
})
afterEach(() => {
  wrapper?.unmount()
  vi.useRealTimers()
})
describe('first run', () => {
  it('continues the same progress after login and saves only the playback toggle', async () => {
    route.query = { step: 'playback' }
    const vm = await render(Setup)
    expect(wrapper.findAll('nav li')).toHaveLength(11)
    expect(wrapper.find('header button').exists()).toBe(false)
    expect(wrapper.findAll('nav [aria-current="step"]')).toHaveLength(1)
    expect(wrapper.find('nav [aria-current="step"]').text()).toContain('7setupGuide.playback')
    svc.saveTranscodingSettings.mockResolvedValue({ enabled: true })
    await vm.toggleTranscoding(true)
    expect(svc.saveTranscodingSettings).toHaveBeenCalledWith({ enabled: true })
    expect(vm.transcoding).toBe(true)
  })
  it('lets an offline server retry before showing the installation form', async () => {
    route.meta.installStatusFailed = true
    const vm = await render(Install)
    expect(svc.getInstallStatus).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain('setupGuide.statusFailed')
    await vm.checkInstallStatus()
    expect(vm.statusFailed).toBe(false)
    expect(vm.form.locale).toBe('en-US')
  })
  it('refreshes system checks with the current key and locks again when it expires', async () => {
    const vm = await render(Install)
    vm.setupKey = 'test-key'
    await vm.unlockSetup()
    vm.step = 2
    svc.getInstallWizard.mockResolvedValueOnce({
      steps: [{ id: 'system', details: { writable: true } }],
    })
    await vm.checkInstallStatus()
    expect(svc.getInstallWizard).toHaveBeenNthCalledWith(2, 'test-key')
    expect(vm.checks.writable).toBe(true)
    vm.form.password = vm.form.password_confirm = 'temporary input'
    vm.form.graphics = { video: 'gpu' }
    svc.getInstallWizard.mockRejectedValueOnce({ response: { status: 403 } })
    await vm.checkInstallStatus()
    expect(vm.unlocked).toBe(false)
    expect(vm.setupKey).toBe('')
    expect(vm.step).toBe(1)
    expect(vm.form.password).toBe('')
    expect(vm.form.password_confirm).toBe('')
    expect(vm.form.graphics).toEqual({})
    expect(vm.checks).toEqual({})
    expect(vm.error).toBe('installPage.invalidKey')
    await vm.checkInstallStatus()
    expect(svc.getInstallWizard).toHaveBeenCalledTimes(3)
  })
  it('handles another tab creating the account between entering and submitting the key', async () => {
    const vm = await render(Install)
    svc.getInstallWizard.mockRejectedValueOnce({ response: { status: 401 } })
    vm.setupKey = 'already-used'
    await vm.unlockSetup()
    expect(vm.alreadyInstalled).toBe(true)
    expect(vm.unlocked).toBe(false)
    expect(vm.setupKey).toBe('')
  })
  it.each([true, false])(
    'checks whether a lost setup response committed the account (installed %s)',
    async (installed) => {
      const vm = await render(Install)
      vm.setupKey = 'test-key'
      await vm.unlockSetup()
      vm.step = 4
      vm.form.password = vm.form.password_confirm = 'temporary input'
      svc.setupInstall.mockRejectedValueOnce(new Error('connection lost'))
      svc.getInstallStatus.mockResolvedValueOnce({ installed })
      await vm.handleInstall()
      expect(svc.getInstallStatus).toHaveBeenCalledOnce()
      expect(svc.localLogin).not.toHaveBeenCalled()
      expect(svc.setupInstall).toHaveBeenCalledOnce()
      expect(vm.alreadyInstalled).toBe(installed)
      expect(vm.unlocked).toBe(!installed)
      if (installed) {
        expect(vm.setupKey).toBe('')
        expect(vm.form.password).toBe('')
        expect(vm.form.password_confirm).toBe('')
        expect(wrapper.text()).toContain('installPage.alreadyInstalled')
      } else {
        expect(vm.step).toBe(4)
        expect(vm.error).toBe('installPage.error')
        expect(vm.form.password).toBe('temporary input')
      }
    },
  )
  it('only retries the status check when the setup result is unknown', async () => {
    const vm = await render(Install)
    vm.setupKey = 'test-key'
    await vm.unlockSetup()
    vm.step = 4
    svc.setupInstall.mockRejectedValueOnce({ response: { status: 504 } })
    svc.getInstallStatus.mockRejectedValueOnce(new Error('offline'))
    await vm.handleInstall()
    expect(wrapper.text()).toContain('setupGuide.statusFailed')
    await vm.handleInstall()
    svc.getInstallStatus.mockResolvedValueOnce({ installed: true })
    await vm.checkInstallStatus()
    expect(vm.setupKey).toBe('')
    expect(vm.alreadyInstalled).toBe(true)
    expect(svc.setupInstall).toHaveBeenCalledOnce()
  })
  it.each([
    ['Invalid private settings', 3, 'reviewAccount'],
    [{ code: 'invalid_graphics' }, 2, 'reviewGraphics'],
  ])(
    'returns to the rejected step for %j without losing the account',
    async (detail, step, key) => {
      const vm = await render(Install)
      vm.setupKey = 'test-key'
      await vm.unlockSetup()
      vm.form.email = 'test@example.org'
      vm.goToStep(4)
      svc.setupInstall.mockRejectedValueOnce({ response: { status: 422, data: { detail } } })
      await vm.handleInstall()
      expect(vm.step).toBe(step)
      expect(vm.error).toBe('installPage.' + key)
      expect(vm.form.email).toBe('test@example.org')
      expect(vm.setupKey).toBe('test-key')
      expect(svc.localLogin).not.toHaveBeenCalled()
      vm.goToStep(step + 1)
      expect(vm.error).toBe('')
    },
  )
  it('does not save a guessed host and only saves a changed origin once on navigation', async () => {
    route.query = { step: 'network' }
    const vm = await render(Setup)
    expect(vm.url).toBe('')
    expect(await svc.stepGuard()).toBe(true)
    expect(svc.updateSystemSettings).not.toHaveBeenCalled()
    vm.url = 'https://Streamarr.example.org:443/'
    expect(await svc.stepGuard()).toBe(true)
    expect(vm.url).toBe('https://streamarr.example.org')
    expect(await svc.stepGuard()).toBe(true)
    expect(svc.updateSystemSettings).toHaveBeenCalledExactlyOnceWith({ app_url: vm.url })
  })
  it('keeps invalid or unsaved addresses on the step until fixed or discarded', async () => {
    route.query = { step: 'network' }
    svc.getInstallWizard.mockResolvedValueOnce({
      steps: [{ id: 'network', details: { app_url: 'https://old.example.org' } }],
    })
    const vm = await render(Setup)
    expect(vm.url).toBe('https://old.example.org')
    vm.url = 'https://streamarr.example.org/path'
    expect(await svc.stepGuard()).toBe(false)
    expect(svc.updateSystemSettings).not.toHaveBeenCalled()
    vm.url = 'https://new.example.org'
    svc.updateSystemSettings.mockRejectedValueOnce(new Error('offline'))
    expect(await svc.stepGuard()).toBe(false)
    expect(vm.saveFailed).toBe(true)
    expect(vm.url).toBe('https://new.example.org')
    vm.resetAddress()
    expect(vm.saveFailed).toBe(false)
    expect(vm.url).toBe('https://old.example.org')
    expect(await svc.stepGuard()).toBe(true)
    expect(svc.updateSystemSettings).toHaveBeenCalledTimes(1)
  })
  it('only loads playback settings on their step and allows a failed request to be retried', async () => {
    const vm = await render(Setup)
    expect(svc.getTranscodingSettings).not.toHaveBeenCalled()
    svc.getTranscodingSettings.mockRejectedValueOnce(new Error('offline'))
    route.query = { step: 'playback' }
    await flushPromises()
    expect(vm.playbackFailed).toBe(true)
    expect(vm.transcoding).toBe(null)
    await vm.loadPlayback()
    expect(vm.playbackFailed).toBe(false)
    expect(vm.transcoding).toBe(false)
    expect(svc.getTranscodingSettings).toHaveBeenCalledTimes(2)
  })
  it('reads back an unconfirmed playback change without resetting the scan choice', async () => {
    route.query = { step: 'playback' }
    const vm = await render(Setup)
    vm.scan = false
    svc.saveTranscodingSettings.mockRejectedValueOnce(new Error('response lost'))
    await vm.toggleTranscoding(true)
    expect(vm.playbackFailed).toBe(true)
    expect(vm.transcoding).toBe(null)
    svc.getTranscodingSettings.mockResolvedValueOnce({ enabled: true })
    await Promise.all([vm.loadPlayback(), vm.loadPlayback()])
    expect(svc.saveTranscodingSettings).toHaveBeenCalledTimes(1)
    expect(svc.getTranscodingSettings).toHaveBeenCalledTimes(2)
    expect(svc.getInstallWizard).toHaveBeenCalledTimes(1)
    expect(vm.transcoding).toBe(true)
    expect(vm.scan).toBe(false)
  })
  it.each([true, false])(
    'uses normal sign-in and keeps the setup destination (success %s)',
    async (ok) => {
      svc.setupInstall.mockResolvedValue({ success: true })
      if (!ok) svc.localLogin.mockRejectedValueOnce(new Error('offline'))
      const vm = await render(Install)
      expect(svc.getInstallWizard).not.toHaveBeenCalled()
      vm.setupKey = 'test-key'
      await vm.unlockSetup()
      expect(svc.getInstallWizard).toHaveBeenCalledWith('test-key')
      Object.assign(vm.form, {
        email: 'test@example.org',
        password: 'Example1',
        password_confirm: 'Example1',
      })
      await vm.handleInstall()
      expect(svc.setupInstall).toHaveBeenCalledWith(expect.any(Object), 'test-key')
      expect(vm.setupKey).toBe('')
      expect(svc.localLogin).toHaveBeenCalledWith('test@example.org', 'Example1')
      expect(vm.form.password).toBe('')
      expect(svc.replace).toHaveBeenCalledWith(
        ok ? '/admin/setup' : { path: '/auth/login', query: { redirect: '/admin/setup' } },
      )
    },
  )
  it('offers Link between the server address and review without requiring a linked account', async () => {
    svc.cloudConnection.mockResolvedValue({ configured: true, connected: false })
    route.query = { step: 'network' }
    const vm = await render(Setup)
    expect(svc.cloudConnection).not.toHaveBeenCalled()
    const next = () => wrapper.findAll('button[data-to]').map((b) => b.attributes('data-to'))
    expect(next()).toContain('/admin/setup?step=link')
    route.query = { step: 'link' }
    await flushPromises()
    expect(vm.step).toBe('link')
    expect(wrapper.text()).toContain('setupGuide.linkServices')
    expect(wrapper.text()).toContain('cloud.start')
    expect(svc.cloudConnection).toHaveBeenCalledWith(undefined)
    expect(svc.cloudUsage).not.toHaveBeenCalled()
    expect(svc.cloudBackup).not.toHaveBeenCalled()
    expect(next()).toContain('/admin/setup?step=finish')
  })
  it('lists inactive types for configuration and excludes them from scans', async () => {
    svc.listLibraries.mockResolvedValue([{ guid: 'id', type: 'BOOKS', enabled: false }])
    const vm = await render(Setup)
    expect(svc.listLibraries).toHaveBeenCalledWith({ include_disabled: true })
    expect(vm.choices).toHaveLength(1)
    expect(vm.libraries).toEqual([])
    expect(vm.scan).toBe(false)
    expect(wrapper.text()).toContain('adminLibrary.disabled')
    expect(wrapper.find('[data-target="/admin/libraries/books"]').exists()).toBe(false)
    vm.editLibrary(vm.choices[0])
    vm.draft.enabled = true
    vm.draft.path = '/library/../private'
    await vm.saveLibrary()
    expect(svc.saveLibraryConfig).not.toHaveBeenCalled()
    vm.draft.path = '/library/books'
    svc.saveLibraryConfig
      .mockRejectedValueOnce(new Error('offline'))
      .mockResolvedValueOnce({ enable_library: true, library_path: '/library/books' })
    await vm.saveLibrary()
    expect(vm.editorOpen).toBe(true)
    expect(vm.libraries).toHaveLength(0)
    await vm.saveLibrary()
    expect(svc.saveLibraryConfig).toHaveBeenLastCalledWith('books', {
      enable_library: true,
      library_path: '/library/books',
    })
    expect(vm.editorOpen).toBe(false)
    expect(vm.libraries).toHaveLength(1)
    expect(vm.scan).toBe(true)
    expect(svc.replace).not.toHaveBeenCalled()
  })
  it.each(['forbidden', 'legacy'])(
    'redirects after completion without loading admin data (%s)',
    async (reason) => {
      route.query = { step: 'finish', run: 'old-run' }
      if (reason === 'forbidden')
        svc.getInstallWizard.mockRejectedValueOnce({ response: { status: 403 } })
      else svc.getInstallWizard.mockResolvedValueOnce({ completed: true })
      const vm = await render(Setup)
      expect(svc.replace).toHaveBeenCalledWith('/admin/settings')
      expect(wrapper.find('nav').exists()).toBe(false)
      expect(svc.listLibraries).not.toHaveBeenCalled()
      expect(svc.getTaskRun).not.toHaveBeenCalled()
      await vm.finish()
      expect(svc.runTask).not.toHaveBeenCalled()
    },
  )
  it('only queues the initial scan after this tab completes onboarding', async () => {
    route.query = { step: 'finish' }
    svc.runTask.mockResolvedValue({ run_id: 'test-run' })
    svc.completeInstallWizard.mockRejectedValueOnce(new Error('offline'))
    const vm = await render(Setup)
    await vm.finish()
    expect(svc.runTask).not.toHaveBeenCalled()
    await vm.finish()
    expect(svc.runTask).toHaveBeenCalledTimes(1)
    expect(svc.replace).toHaveBeenCalledWith({
      path: '/admin/tasks/scan/test-run',
    })
  })
  it('allows finishing without media or a scan', async () => {
    svc.listLibraries.mockResolvedValue([])
    route.query = { step: 'finish' }
    const vm = await render(Setup)
    expect(wrapper.text()).toContain('setupGuide.noLibraries')
    await vm.finish()
    expect(svc.runTask).not.toHaveBeenCalled()
    expect(svc.replace).toHaveBeenCalledWith('/')
  })
  it('follows the same job after reload and shows local items after completion', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
    svc.getTaskRun
      .mockResolvedValueOnce({ task_id: 'scan_media_libraries', status: 'queued' })
      .mockResolvedValueOnce({ task_id: 'scan_media_libraries', status: 'completed' })
    svc.listMediaItems.mockResolvedValue({ items: [{ guid: '1', title: 'Spring' }] })
    await render(Scan, { runId: 'test-run' })
    expect(svc.getInstallWizard).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain('setupGuide.queued')
    await vi.advanceTimersByTimeAsync(3100)
    expect(svc.getTaskRun).toHaveBeenCalledWith('test-run')
    expect(svc.runTask).not.toHaveBeenCalled()
    expect(svc.listMediaItems).toHaveBeenCalledWith(
      { availability: 'local', include_children: true, per_page: 5 },
      { fresh: true },
    )
    expect(wrapper.text()).toContain('Spring')
  })
  it.each([
    ['failed', 'scanFailed'],
    ['failed', 'scanBusy', 'library_scan_already_running'],
    ['completed', 'scanEmpty'],
    ['cancelled', 'scanCancelled'],
  ])('reports %s scans without titles as %s', async (status, label, error) => {
    svc.getTaskRun.mockResolvedValue({ task_id: 'scan_media_libraries', status, error })
    svc.listMediaItems.mockResolvedValue({ items: [] })
    await render(Scan, { runId: 'test-run' })
    expect(wrapper.text()).toContain('setupGuide.' + label)
    if (label === 'scanBusy') expect(wrapper.text()).not.toContain('setupGuide.rescan')
  })
  it('keeps setup actions out of a library that already has metadata', async () => {
    svc.isSuperuser = true
    await render(LibraryEmptyState, { mediaType: 'BOOKS', onlyMetadata: true })
    expect(wrapper.text()).toContain('setupGuide.noAvailableTitles')
    expect(wrapper.text()).toContain('setupGuide.discoverTitles')
    expect(wrapper.text()).not.toContain('/library')
    expect(wrapper.find('button').exists()).toBe(false)
  })
  it('only shows enabled folders and actions to admins', async () => {
    svc.availableLibraries.push(
      { guid: 'books', type: 'BOOKS', path: '/library/books', enabled: true },
      { guid: 'shows', type: 'SHOWS', path: '/library/shows', enabled: false },
    )
    svc.isSuperuser = false
    await render(LibraryEmptyState)
    expect(wrapper.text()).toContain('setupGuide.emptyCatalogUser')
    expect(wrapper.text()).not.toContain('/library')
    expect(wrapper.find('button').exists()).toBe(false)
    wrapper.unmount()
    svc.isSuperuser = true
    await render(LibraryEmptyState, { mediaType: 'BOOKS' })
    expect(wrapper.text()).toContain('/library/books')
    expect(wrapper.text()).not.toContain('/library/movies')
    await wrapper.setProps({ mediaType: null })
    expect(wrapper.text()).toContain('/library/movies')
    expect(wrapper.text()).not.toContain('/library/shows')
  })
  it('opens library settings without offering a scan when all libraries are disabled', async () => {
    svc.availableLibraries = []
    await render(LibraryEmptyState)
    expect(wrapper.text()).toContain('setupGuide.enableLibrary')
    expect(wrapper.text()).not.toContain('setupGuide.rescan')
    expect(wrapper.get('button').attributes('data-to')).toBe('/admin/libraries')
  })
  it('starts one new scan and follows the updated route without reopening setup', async () => {
    svc.getTaskRun.mockResolvedValue({ task_id: 'scan_media_libraries', status: 'completed' })
    svc.listMediaItems.mockResolvedValueOnce({ items: [] }).mockResolvedValueOnce({
      items: [{ guid: '2', title: 'Motion Study' }],
    })
    svc.runTask.mockResolvedValue({ run_id: 'new-run' })
    await render(Scan, { runId: 'old-run' })
    const scan = wrapper.getComponent(LibraryEmptyState)
    await Promise.all([scan.vm.startScan({ replace: true }), scan.vm.startScan({ replace: true })])
    expect(svc.runTask).toHaveBeenCalledExactlyOnceWith('scan_media_libraries')
    expect(svc.replace).toHaveBeenCalledWith({ path: '/admin/tasks/scan/new-run' })
    await wrapper.setProps({ runId: 'new-run' })
    await flushPromises()
    expect(svc.invalidateApiCache).toHaveBeenCalledTimes(2)
    expect(wrapper.text()).toContain('Motion Study')
    expect(svc.getInstallWizard).not.toHaveBeenCalled()
  })
  it('discards late results of a previous scan and never treats unknown status as empty', async () => {
    let finish
    svc.getTaskRun
      .mockResolvedValueOnce({ task_id: 'scan_media_libraries', status: 'completed' })
      .mockResolvedValueOnce({ task_id: 'scan_media_libraries', status: 'unknown' })
    svc.listMediaItems.mockReturnValueOnce(
      new Promise((resolve) => {
        finish = resolve
      }),
    )
    await render(Scan, { runId: 'earlier' })
    await wrapper.setProps({ runId: 'current' })
    finish({ items: [{ guid: 'old', title: 'Old result' }] })
    await flushPromises()
    expect(wrapper.text()).toContain('setupGuide.scanUnknown')
    expect(wrapper.text()).not.toContain('Old result')
    expect(wrapper.findComponent(LibraryEmptyState).exists()).toBe(false)
  })
})
