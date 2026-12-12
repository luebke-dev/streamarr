import { mount, flushPromises } from '@vue/test-utils'
import { reactive, ref } from 'vue'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import Install from 'src/pages/auth/InstallPage.vue'
import Setup from 'src/pages/admin/SetupPage.vue'
import Scan from 'src/pages/admin/SetupScan.vue'
import Create from 'src/pages/admin/CreateLibraryPage.vue'

const svc = vi.hoisted(() =>
  Object.fromEntries(
    [
      'getInstallStatus',
      'getInstallWizard',
      'completeInstallWizard',
      'setupInstall',
      'localLogin',
      'listLibraries',
      'getSystemSettings',
      'getLibraryTypes',
      'getLibraryPlugins',
      'getLibraryMetadataProviders',
      'libraryFolders',
      'createLibrary',
      'runTask',
      'getTaskRun',
      'listMediaItems',
      'replace',
    ].map((name) => [name, vi.fn()]),
  ),
)
const route = reactive({ query: {} })
vi.mock('vue-router', () => ({ useRouter: () => svc, useRoute: () => route }))
vi.mock('vue-i18n', () => ({ useI18n: () => ({ t: (key) => key, locale: ref('en-US') }) }))
vi.mock('src/composables/useBackgroundRotation', () => ({ useBackgroundRotation: () => ({}) }))
vi.mock('src/stores/auth', () => ({ useAuthStore: () => svc }))
vi.mock('src/stores/settings', () => ({ useSettingsStore: () => ({}) }))
vi.mock('src/services/authService', () => svc)
vi.mock('src/services/libraryAdminService', () => svc)
vi.mock('src/services/systemAdminService', () => svc)
vi.mock('src/services/acquisitionAdminService', () => svc)
vi.mock('src/composables/useUnifiedMedia', () => svc)
const global = {
  mocks: { $t: (key) => key },
  stubs: {
    QPage: { template: '<div><slot /></div>' },
    QItem: { template: '<div><slot /></div>' },
    QBtn: { props: ['label', 'to'], template: '<button>{{label}}</button>' },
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
  svc.getInstallStatus.mockResolvedValue({ installed: false })
  svc.getInstallWizard.mockResolvedValue({ steps: [], completed: false })
  svc.listLibraries.mockResolvedValue([{ guid: 'id', name: 'Films' }])
  svc.getSystemSettings.mockResolvedValue({})
  svc.getLibraryTypes.mockResolvedValue([{ type: 'MOVIES', label: 'Movies' }])
  svc.getLibraryPlugins.mockResolvedValue([{ id: 'movies', library_type: 'MOVIES' }])
  svc.getLibraryMetadataProviders.mockResolvedValue({})
  svc.libraryFolders.mockResolvedValue([{ key: 'movies_library', path: '/library/movies' }])
})
afterEach(() => {
  wrapper?.unmount()
  vi.useRealTimers()
})
describe('first run', () => {
  it('lets an offline server retry before showing the installation form', async () => {
    svc.getInstallStatus.mockRejectedValueOnce(new Error('offline'))
    const vm = await render(Install)
    expect(wrapper.text()).toContain('setupGuide.statusFailed')
    await vm.checkInstallStatus()
    expect(vm.statusFailed).toBe(false)
    expect(vm.form.locale).toBe('en-US')
  })
  it.each([true, false])(
    'uses normal sign-in and keeps the setup destination (success %s)',
    async (ok) => {
      svc.setupInstall.mockResolvedValue({ success: true })
      if (!ok) svc.localLogin.mockRejectedValueOnce(new Error('offline'))
      const vm = await render(Install)
      Object.assign(vm.form, {
        email: 'test@example.org',
        password: 'Example1',
        password_confirm: 'Example1',
      })
      await vm.handleInstall()
      expect(svc.localLogin).toHaveBeenCalledWith('test@example.org', 'Example1')
      expect(vm.form.password).toBe('')
      expect(svc.replace).toHaveBeenCalledWith(
        ok ? '/admin/setup' : { path: '/auth/login', query: { redirect: '/admin/setup' } },
      )
    },
  )
  it('suggests a mounted folder, preserves a custom name and shows conflicts', async () => {
    route.query = { setup: 'libraries', type: 'MOVIES' }
    svc.createLibrary.mockRejectedValueOnce({ response: { status: 409 } })
    const vm = await render(Create)
    expect(vm.library).toMatchObject({
      name: 'Movies',
      path: '/library/movies',
      plugin_id: 'movies',
    })
    vm.library.name = 'Films'
    await vm.createLibrary()
    expect(wrapper.text()).toContain('adminLibrary.duplicateLibraryTypeHint')
    expect(vm.library.name).toBe('Films')
  })
  it('will not queue a second scan when retrying completion', async () => {
    route.query = { step: 'finish' }
    svc.runTask.mockResolvedValue({ run_id: 'test-run' })
    svc.completeInstallWizard.mockRejectedValueOnce(new Error('offline'))
    const vm = await render(Setup)
    await vm.finish()
    await vm.finish()
    expect(svc.runTask).toHaveBeenCalledTimes(1)
    expect(svc.replace).toHaveBeenCalledWith({
      path: '/admin/setup',
      query: { step: 'finish', run: 'test-run' },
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
    route.query = { step: 'finish', run: 'test-run' }
    svc.getTaskRun
      .mockResolvedValueOnce({ task_id: 'scan_media_libraries', status: 'queued' })
      .mockResolvedValueOnce({ task_id: 'scan_media_libraries', status: 'completed' })
    svc.listMediaItems.mockResolvedValue({ items: [{ guid: '1', title: 'Spring' }] })
    await render(Setup)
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
    ['completed', 'scanEmpty'],
  ])('reports %s scans without titles', async (status, label) => {
    svc.getTaskRun.mockResolvedValue({ task_id: 'scan_media_libraries', status })
    svc.listMediaItems.mockResolvedValue({ items: [] })
    await render(Scan, { runId: 'test-run' })
    expect(wrapper.text()).toContain('setupGuide.' + label)
  })
})
