import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { flushPromises, mount } from '@vue/test-utils'
import { createI18n } from 'vue-i18n'
import { reactive, nextTick } from 'vue'
import { useDesktopUpdates } from 'src/features/desktop/desktopUpdates'
import DesktopUpdatePrompt from 'src/features/desktop/DesktopUpdatePrompt.vue'
import DesktopUpdatesSection from 'src/features/desktop/DesktopUpdatesSection.vue'
import de from 'src/i18n/de-DE'
import en from 'src/i18n/en-US'

const mock = vi.hoisted(() => ({ invoke: vi.fn(), server: vi.fn(), saved: null, desktop: true }))
vi.mock('@tauri-apps/api/core', () => ({ invoke: mock.invoke, Channel: class {} }))
vi.mock('src/features/admin/system/systemAdminService', () => ({ getSystemSettings: mock.server }))
vi.mock('src/platform/runtime', () => ({ isDesktopApp: () => mock.desktop }))
vi.mock('quasar', async (original) => ({
  ...(await original()),
  LocalStorage: {
    getItem: () => mock.saved,
    set: (_, settings) => {
      mock.saved = settings
    },
  },
}))
vi.mock('src/shared/session/auth', () => ({ useAuthStore: () => mock.auth }))
vi.mock('src/features/music/audioPlayer', () => ({ useAudioPlayerStore: () => mock.audio }))
vi.mock('src/features/playback/videoPlayer', () => ({ useVideoPlayerStore: () => mock.video }))
vi.mock('vue-router', () => ({ useRoute: () => mock.route }))

const server = { minimum: '2026.12.0-beta.2', recommended: '2027.1.0-beta.2' }
const ready = { version: '2027.1.0-beta.2', belowMinimum: false }
let updates
let pinia
let wrapper
function show(component = DesktopUpdatePrompt, locale = 'de') {
  wrapper = mount(component, {
    global: {
      plugins: [pinia, createI18n({ legacy: false, locale, messages: { de, en } })],
      stubs: {
        QDialog: { props: ['modelValue'], template: '<div v-if="modelValue"><slot/></div>' },
        QCard: { template: '<div><slot/></div>' },
        QCardSection: { template: '<div><slot/></div>' },
        QCardActions: { template: '<div><slot/></div>' },
        QBtn: { props: ['label'], template: '<button>{{ label }}</button>' },
        QIcon: true,
        QSeparator: true,
        QBtnToggle: true,
        QToggle: true,
        QLinearProgress: true,
      },
    },
  })
  return wrapper
}

beforeEach(() => {
  vi.useFakeTimers()
  vi.stubEnv('STREAMARR_VERSION', '2026.12.0-beta.2')
  pinia = createPinia()
  setActivePinia(pinia)
  mock.server
    .mockReset()
    .mockResolvedValue({ desktop_update: { ...server, url: 'https://example.org' } })
  mock.invoke.mockReset().mockResolvedValue(ready)
  mock.saved = null
  mock.desktop = true
  mock.route = reactive({ name: 'home' })
  mock.auth = reactive({ isLoggedIn: true, serverUnavailable: false })
  mock.video = reactive({ isPlaying: false, sessionId: '' })
  mock.audio = reactive({ isPlaying: false })
  updates = useDesktopUpdates()
  updates.connection(true)
})

it('defaults to the preview channel for RC installs and respects a saved choice', () => {
  vi.stubEnv('STREAMARR_VERSION', '2026.12.0-rc.1')
  expect(useDesktopUpdates(createPinia()).channel).toBe('beta')
  mock.saved = { channel: 'stable' }
  expect(useDesktopUpdates(createPinia()).channel).toBe('stable')
})

it('shows the server policy without offering an in-app installer for Flatpak', async () => {
  mock.invoke.mockResolvedValue({ version: null, belowMinimum: true, flatpak: true })
  updates.connection(true)
  await updates.check()
  const view = show(DesktopUpdatesSection, 'en')
  expect(view.text()).toContain('Flatpak')
  expect(view.text()).toContain(server.minimum)
  expect(view.text()).toContain(server.recommended)
  expect(view.findAll('button')).toHaveLength(0)
  expect(updates.confirm).toBe(false)
})

afterEach(() => {
  wrapper?.unmount()
  wrapper = null
  vi.unstubAllEnvs()
  vi.useRealTimers()
})

it('prepares automatically, shows progress and asks before installing', async () => {
  mock.invoke.mockImplementationOnce(async (_, { progress }) => {
    progress.onmessage(44)
    expect(updates.status).toBe('downloading')
    expect(updates.progress).toBe(44)
    return ready
  })
  const prompt = show()
  await vi.advanceTimersByTimeAsync(5100)
  expect(mock.invoke).toHaveBeenCalledTimes(1)
  expect(mock.invoke).toHaveBeenCalledWith('check_for_update', {
    channel: 'beta',
    server,
    progress: expect.anything(),
  })
  expect(prompt.text()).toContain('2027.1.0-beta.2')
  const buttons = prompt.findAll('button')
  await buttons[0].trigger('click')
  expect(updates.confirm).toBe(false)
  await updates.install()
  expect(mock.invoke).toHaveBeenCalledTimes(1)
  await vi.advanceTimersByTimeAsync(6 * 60 * 60 * 1000)
  expect(mock.invoke).toHaveBeenCalledTimes(2)
  expect(updates.confirm).toBe(false)
  updates.confirm = true
  await nextTick()
  mock.server.mockResolvedValueOnce({ desktop_update: { ...server, recommended: '2027.1.0' } })
  await prompt.findAll('button')[1].trigger('click')
  await flushPromises()
  expect(mock.invoke).toHaveBeenLastCalledWith('install_desktop_update', {
    channel: 'beta',
    server: { ...server, recommended: '2027.1.0' },
    version: ready.version,
  })
})

it('waits for login, games, audio and minimized video sessions', async () => {
  mock.auth.isLoggedIn = false
  show()
  await vi.advanceTimersByTimeAsync(6500)
  expect(mock.server).not.toHaveBeenCalled()
  mock.route.name = 'play'
  mock.auth.isLoggedIn = true
  await vi.advanceTimersByTimeAsync(6500)
  mock.audio.isPlaying = true
  mock.route.name = 'home'
  await vi.advanceTimersByTimeAsync(6500)
  mock.video.sessionId = 'minimized'
  mock.audio.isPlaying = false
  await vi.advanceTimersByTimeAsync(6500)
  expect(mock.invoke).not.toHaveBeenCalled()
  mock.video.sessionId = ''
  await vi.advanceTimersByTimeAsync(6500)
  expect(mock.invoke).toHaveBeenCalledTimes(1)
  mock.video.isPlaying = true
  await updates.install()
  expect(mock.invoke).toHaveBeenCalledTimes(1)
})

it('never offers an update from a previously selected server after logout', async () => {
  let complete
  mock.invoke.mockImplementationOnce(
    () =>
      new Promise((resolve) => {
        complete = resolve
      }),
  )
  const work = updates.check()
  await flushPromises()
  updates.connection(false)
  updates.connection(true)
  complete(ready)
  await work
  expect(updates.confirm).toBe(false)
  expect(updates.version).toBe(null)
})

it('discards the pending approval when the server withdraws its recommendation', async () => {
  await updates.check()
  mock.invoke.mockRejectedValueOnce('serverPolicy')
  await updates.install()
  expect(updates.version).toBeNull()
  expect(updates.confirm).toBe(false)
  expect(updates.issue).toBe('serverPolicy')
})

it('waits six hours after a check and retries failed requests after thirty minutes', async () => {
  mock.invoke.mockResolvedValue({ version: null, belowMinimum: false })
  show()
  await vi.advanceTimersByTimeAsync(5000)
  expect(mock.server).toHaveBeenCalledTimes(1)
  await vi.advanceTimersByTimeAsync(6 * 3600000 - 1)
  expect(mock.server).toHaveBeenCalledTimes(1)
  mock.server.mockRejectedValueOnce(new Error('offline'))
  await vi.advanceTimersByTimeAsync(1)
  expect(updates.status).toBe('error')
  await vi.advanceTimersByTimeAsync(30 * 60000 - 1)
  expect(mock.server).toHaveBeenCalledTimes(2)
  await vi.advanceTimersByTimeAsync(1)
  expect(updates.status).toBe('current')
  expect(mock.server).toHaveBeenCalledTimes(3)
})

it('requires a new click after an offline server prevents approval', async () => {
  const prompt = show()
  await updates.check()
  mock.server.mockRejectedValueOnce(new Error('offline'))
  await updates.install()
  expect(updates.issue).toBe('offline')
  expect(prompt.text()).toContain(de.desktopUpdates.error)
  expect(mock.invoke).toHaveBeenCalledTimes(1)
  await vi.advanceTimersByTimeAsync(7 * 3600000)
  expect(mock.invoke).toHaveBeenCalledTimes(1)
  await updates.install()
  expect(mock.invoke).toHaveBeenCalledTimes(2)
})

it('does not interrupt a video that starts during the download', async () => {
  const prompt = show()
  mock.invoke.mockImplementationOnce(async () => {
    mock.video.sessionId = 'playing'
    return ready
  })
  await updates.check()
  await nextTick()
  expect(prompt.text()).not.toContain(ready.version)
  mock.video.sessionId = ''
  await nextTick()
  expect(prompt.text()).toContain(ready.version)
  updates.later()
  await vi.advanceTimersByTimeAsync(6 * 3600000)
  expect(updates.confirm).toBe(false)
  expect(mock.invoke.mock.calls.every(([command]) => command === 'check_for_update')).toBe(true)
})

it('uses the saved channel only on this device and allows manual checks when automation is off', async () => {
  await updates.preferences('stable', false)
  expect(mock.saved).toEqual({ channel: 'stable', automatic: false })
  await updates.checkIfDue()
  expect(mock.server).not.toHaveBeenCalled()
  mock.invoke.mockResolvedValueOnce({ version: null, belowMinimum: false })
  await updates.check()
  expect(mock.invoke.mock.calls[0][1].channel).toBe('stable')
  expect(updates.status).toBe('current')
  expect(updates.confirm).toBe(false)
  expect(useDesktopUpdates(createPinia()).channel).toBe('stable')
})

it('never passes a URL to the updater or accepts a missing policy', async () => {
  mock.server.mockResolvedValue({})
  await updates.check()
  expect(mock.invoke).not.toHaveBeenCalled()
  expect(updates.issue).toBe('serverPolicy')
  mock.desktop = false
  await updates.check()
  expect(mock.server).toHaveBeenCalledTimes(1)
})

it.each(['verification', 'rateLimit', 'invalidRelease', 'offline'])(
  'has no install path after %s',
  async (issue) => {
    mock.invoke.mockRejectedValueOnce(issue)
    await updates.check()
    expect(updates.issue).toBe(issue)
    expect(updates.status).toBe('error')
    expect(updates.version).toBeNull()
    expect(updates.confirm).toBe(false)
    await updates.install()
    expect(mock.invoke).toHaveBeenCalledTimes(1)
  },
)

it.each(['en', 'de'])('renders the minimum and recommendation in %s', async (locale) => {
  mock.invoke.mockResolvedValueOnce({ version: null, belowMinimum: true })
  await updates.check()
  const section = show(DesktopUpdatesSection, locale)
  expect(section.text()).toContain(server.minimum)
  expect(section.text()).toContain(server.recommended)
  expect(section.text()).toContain(locale === 'de' ? 'neuere App' : 'newer app')
  expect(section.text()).not.toContain('desktopUpdates.')
})
