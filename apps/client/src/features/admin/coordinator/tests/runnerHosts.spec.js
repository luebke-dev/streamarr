import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, expect, it, vi } from 'vitest'
import RunnerHosts from 'src/features/admin/coordinator/RunnerHosts.vue'
import RunnerTranscodingDefaults from 'src/features/admin/coordinator/RunnerTranscodingDefaults.vue'
import TranscodingOptions from 'src/features/admin/coordinator/TranscodingOptions.vue'
import { formatSummary } from 'src/features/admin/coordinator/transcoding'
import SetupGraphics from 'src/features/setup/SetupGraphics.vue'
import { gpuChoices, gpuLabel } from 'src/features/setup/gpuChoices'

const api = vi.hoisted(() => ({
  listRunnerHosts: vi.fn(),
  addRunnerHost: vi.fn(),
  updateRunnerHost: vi.fn(),
  removeRunnerHost: vi.fn(),
  getTranscodingSettings: vi.fn(),
  saveTranscodingSettings: vi.fn(),
}))
vi.mock('src/features/admin/game-runtimes/gameRuntimesService', () => api)
vi.mock('src/features/admin/libraries/libraryAdminService', () => api)
vi.mock('quasar', async (original) => ({
  ...(await original()),
  useQuasar: () => ({ notify: vi.fn() }),
}))
vi.mock('vue-i18n', () => ({ useI18n: () => ({ t: (key) => key }) }))

const gpu = {
  id: 'a'.repeat(16),
  name: 'GPU',
  roles: ['gaming', 'video'],
  tested: 1000,
  codecs: { h264: { encode: true, decode: true }, vp9: { encode: null, decode: false } },
  encoders: ['h264'],
}
const other = { ...gpu, roles: ['gaming'], id: 'b'.repeat(16) }
const defaults = {
  ffmpeg_image: null,
  enabled: true,
  max_resolution: '1080p',
  thread_count: 0,
  hls_segment_duration: 6,
  default_crf: 23,
  max_concurrent_transcodes: 0,
  default_video_bitrate: '5000k',
  trickplay_cache_max_gb: 5,
  allowed_video_codecs: ['h264', 'h265'],
  allowed_audio_codecs: ['aac'],
}
const create = (overrides = {}) => ({
  id: 'default',
  builtin: true,
  revision: 3,
  name: 'Home',
  url: 'http://coordinator:8009',
  roles: ['gaming', 'video', 'analysis', 'files'],
  max_transcodes: 0,
  transcoding: {},
  gaming_gpu: 'auto',
  video_gpu: 'auto',
  capabilities: {
    hostname: 'Server',
    runtime: 'docker',
    devices: [gpu, other],
    roles: ['gaming', 'video', 'analysis', 'files'],
    transcodes: 0,
    analysis: 0,
    games: 0,
  },
  ...overrides,
})
const page = async () => {
  const view = mount(RunnerHosts, { global: { stubs: { RunnerInventory: true } } })
  await flushPromises()
  return view
}

beforeEach(() => {
  vi.resetAllMocks()
  api.listRunnerHosts.mockResolvedValue([create()])
  api.getTranscodingSettings.mockResolvedValue(defaults)
})

it('shares the same device names, roles and real codec results with setup', async () => {
  const setup = mount(SetupGraphics, {
    props: {
      checks: { graphics: { ...create().capabilities, video_ready: true, gaming_ready: true } },
      modelValue: {},
    },
  })
  const admin = await page()
  const label = gpuLabel([gpu, other], gpu)
  expect(label).not.toEqual(gpuLabel([gpu, other], other))
  expect(admin.vm.choices('video')).toEqual(setup.vm.options('video'))
  expect(admin.vm.choices('video').map((i) => i.value)).toEqual(['auto', 'cpu', gpu.id])
  expect(admin.vm.choices('gaming').map((i) => i.value)).toContain(other.id)
  for (const view of [admin, setup]) {
    expect(view.text()).toContain('H.264')
    expect(view.text()).toContain('VP9')
    expect(view.text()).toContain(label)
    view.unmount()
  }
})

it('distinguishes identical hostnames using their origins after pairing', async () => {
  const paired = create({
    builtin: false,
    id: 'b'.repeat(32),
    url: 'https://runner.example.org',
    name: 'Server',
  })
  api.listRunnerHosts.mockResolvedValue([create({ name: '' }), paired])
  const view = await page()
  const origins = () => view.findAll('.host-origin').map((row) => row.text())
  expect(origins()).toEqual([create().url, paired.url])
  view.vm.rows[1].name = 'Game host'
  await view.vm.$nextTick()
  expect(origins()).toEqual([])
  view.unmount()
})

it('leaves a missing assignment visible without enabling it or switching to a different card', () => {
  const choices = gpuChoices([other], 'video', (k) => k, gpu.id)
  expect(choices.at(-1)).toEqual({ value: gpu.id, label: 'hosts.missing', disable: true })
})

it('skips the picker for one host and keeps the GPU assignment inside its task', async () => {
  const view = await page()
  expect(view.find('.runner-list').exists()).toBe(false)
  expect(view.findAll('.device')).toHaveLength(2)
  expect(view.get('[data-role="gaming"]').findAll('.q-select')).toHaveLength(1)
  const video = view.get('[data-role="video"]')
  expect(video.findAll('.gpu-policy .q-select')).toHaveLength(1)
  expect(video.findAll('.host-transcoding .q-select')).toHaveLength(3)
  await video.get('input[type="number"]').setValue('')
  expect(view.vm.valid).toBe(false)
  await video.get('.q-toggle').trigger('click')
  expect(video.find('.q-select').exists()).toBe(false)
  expect(view.vm.valid).toBe(true)
  expect(view.vm.hasChanges).toBe(true)
  expect(view.vm.draft.max_transcodes).toBe(0)
  view.unmount()
})

it('preserves host edits across reselect, switch and reload until saved or discarded', async () => {
  api.listRunnerHosts.mockResolvedValue([
    create(),
    create({ builtin: false, id: 'b'.repeat(32), name: 'Secondary', capabilities: null }),
  ])
  const view = await page()
  const vm = view.vm
  vm.draft.name = 'Edited'
  vm.switchHost(vm.rows[0])
  vm.switchHost(vm.rows[1])
  await vm.load()
  expect(api.listRunnerHosts).toHaveBeenCalledTimes(1)
  expect(vm.draft.name).toBe('Edited')
  expect(vm.current.id).toBe('default')
  api.updateRunnerHost.mockRejectedValueOnce({ response: { status: 409 } })
  await vm.save()
  await vm.save()
  expect(api.updateRunnerHost).toHaveBeenCalledTimes(1)
  await vm.reloadPolicy()
  expect(vm.hasChanges).toBe(false)
  expect(vm.current.name).toBe('Home')
  vm.switchHost(vm.rows[1])
  await flushPromises()
  expect(vm.current.name).toBe('Secondary')
  expect(view.find('.devices').exists()).toBe(false)
  view.unmount()
})

it('sends only an independent revisioned policy, never a secret or the inventory', async () => {
  const view = await page()
  const vm = view.vm
  expect(vm.dirty).toBe(false)
  expect(vm.canRemove).toBe(false)
  vm.draft.roles = ['video']
  vm.draft.video_gpu = gpu.id
  vm.draft.max_transcodes = 65
  await vm.save()
  expect(api.updateRunnerHost).not.toHaveBeenCalled()
  vm.draft.max_transcodes = 2
  api.updateRunnerHost.mockImplementation(async (policy) => create({ ...policy, revision: 4 }))
  await vm.save()
  expect(api.updateRunnerHost).toHaveBeenCalledWith({
    id: 'default',
    revision: 3,
    name: 'Home',
    roles: ['video'],
    gaming_gpu: 'auto',
    steam_apparmor: false,
    proton_apparmor: false,
    video_gpu: gpu.id,
    max_transcodes: 2,
    transcoding: {},
  })
  expect(vm.current.revision).toBe(4)
  expect(vm.dirty).toBe(false)
  vm.draft.name = 'New'
  api.updateRunnerHost.mockRejectedValueOnce({ response: { status: 409 } })
  await vm.save()
  expect(vm.issue).toBe('stale')
  expect(vm.current.name).toBe('Home')
  view.unmount()
})

it('sends only explicit overrides, keeps zero, and resets without editing other hosts', async () => {
  api.listRunnerHosts.mockResolvedValue([
    create({ transcoding: { allowed_video_codecs: ['h264'], thread_count: null } }),
    create({ id: 'other', builtin: false, transcoding: { thread_count: 4 } }),
  ])
  api.updateRunnerHost.mockImplementation(async (policy) =>
    create({ ...policy, revision: policy.revision + 1 }),
  )
  const view = await page()
  const vm = view.vm
  expect(vm.dirty).toBe(false)
  expect(vm.profileSummary).toContain('1080p · H.264 · AAC')
  vm.draft.transcoding.allowed_video_codecs.push('h265')
  expect(vm.current.transcoding.allowed_video_codecs).toEqual(['h264'])
  vm.draft.transcoding.default_crf = 53
  await vm.save()
  expect(api.updateRunnerHost).not.toHaveBeenCalled()
  vm.draft.transcoding = {
    thread_count: 0,
    default_crf: 0,
    max_resolution: '720p',
    hls_segment_duration: 2,
  }
  await vm.save()
  expect(api.updateRunnerHost.mock.calls[0][0].transcoding).toEqual(vm.draft.transcoding)
  expect(api.saveTranscodingSettings).not.toHaveBeenCalled()
  vm.draft.transcoding = {}
  await vm.save()
  expect(api.updateRunnerHost.mock.calls[1][0].transcoding).toEqual({})
  vm.switchHost(vm.rows[1])
  expect(vm.draft.transcoding).toEqual({ thread_count: 4 })
  expect(api.getTranscodingSettings).toHaveBeenCalledTimes(1)
  view.unmount()
})

it('shows the intersection of server and host settings and flags disjoint selections', () => {
  expect(
    formatSummary(
      {
        max_resolution: '4k',
        allowed_video_codecs: ['h265', 'vp9'],
        allowed_audio_codecs: ['opus'],
      },
      defaults,
      'none',
    ),
  ).toBe('1080p · H.265 · none')
  expect(formatSummary({ max_resolution: '480p' }, defaults, 'none')).toBe(
    '480p · H.264, H.265 · AAC',
  )
})

it('clears individual overrides and keeps numeric zero distinct from inheritance', () => {
  const view = mount(TranscodingOptions, {
    props: { modelValue: { thread_count: 3 }, local: true, defaults },
  })
  view.vm.set('thread_count', 0)
  view.vm.set('thread_count', null)
  expect(view.emitted('update:modelValue')).toEqual([[{ thread_count: 0 }], [{}]])
  view.unmount()
})

it('guards global changes and only updates changed fields, including a cleared bitrate', async () => {
  const view = await page()
  const form = view.findComponent(RunnerTranscodingDefaults).vm
  form.draft.default_video_bitrate = null
  expect(view.vm.hasChanges).toBe(true)
  await view.vm.load()
  expect(api.listRunnerHosts).toHaveBeenCalledTimes(1)
  api.saveTranscodingSettings.mockRejectedValueOnce({ response: { status: 422 } })
  await form.save()
  expect(form.error).toBe('transcoding.invalid')
  expect(view.vm.hasChanges).toBe(true)
  api.saveTranscodingSettings.mockResolvedValue({ ...defaults, default_video_bitrate: null })
  await form.save()
  expect(api.saveTranscodingSettings).toHaveBeenLastCalledWith({ default_video_bitrate: null })
  expect(view.vm.hasChanges).toBe(false)
  expect(api.updateRunnerHost).not.toHaveBeenCalled()
  view.unmount()
})

it('clears entered credentials even on failure and refuses to delete a busy host', async () => {
  const view = await page()
  const vm = view.vm
  const details = { name: 'Room', url: 'https://example.org', secret: 'test'.repeat(10) }
  vm.dialog = 'add'
  vm.registration = { ...details }
  api.addRunnerHost.mockRejectedValueOnce({ response: { status: 422 } })
  await vm.submitDialog()
  expect(vm.registration.secret).toBe('')
  expect(vm.issue).toBe('pairError')
  vm.registration.secret = details.secret
  const added = create({ id: 'c'.repeat(32), builtin: false, roles: [] })
  added.capabilities.games = 1
  api.addRunnerHost.mockResolvedValue(added)
  await vm.submitDialog()
  expect(vm.registration).toEqual({})
  expect(vm.current.id).toBe(added.id)
  expect(vm.canRemove).toBe(false)
  vm.dialog = 'delete'
  await vm.submitDialog()
  expect(api.removeRunnerHost).not.toHaveBeenCalled()
  vm.current.capabilities.games = 0
  expect(vm.canRemove).toBe(true)
  await vm.submitDialog()
  expect(api.removeRunnerHost).toHaveBeenCalledWith(added.id)
  expect(vm.current.id).toBe('default')
  view.unmount()
})

it('refreshes pending GPU probes without resetting unsaved roles and stops when ready', async () => {
  vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
  const pending = create()
  pending.capabilities.devices = [{ ...gpu, probing: true, tested: null, codecs: null }]
  api.listRunnerHosts.mockResolvedValueOnce([pending])
  const view = await page()
  try {
    expect(view.text()).toContain('setupGuide.probing')
    view.vm.draft.roles = ['files']
    await vi.advanceTimersByTimeAsync(4000)
    expect(view.text()).toContain('H.264')
    expect(view.vm.draft.roles).toEqual(['files'])
    expect(view.vm.dirty).toBe(true)
    await vi.advanceTimersByTimeAsync(8000)
    expect(api.listRunnerHosts).toHaveBeenCalledTimes(2)
  } finally {
    view.unmount()
    vi.useRealTimers()
  }
})

it('offers the fixed profile independently for Steam and GE-Proton only on opted-in hosts', async () => {
  const view = await page()
  const steam = view.get('[data-policy="steam_apparmor"]')
  const proton = view.get('[data-policy="proton_apparmor"]')
  await steam.trigger('click')
  expect(view.vm.draft.steam_apparmor).toBe(false)
  view.vm.current.capabilities.valve_apparmor = true
  await view.vm.$nextTick()
  await proton.trigger('click')
  expect(view.vm.draft.proton_apparmor).toBe(true)
  expect(view.vm.draft.steam_apparmor).toBe(false)
  api.updateRunnerHost.mockImplementation(async (policy) => create({ ...policy, revision: 4 }))
  await view.vm.save()
  expect(api.updateRunnerHost).toHaveBeenCalledWith(
    expect.objectContaining({ steam_apparmor: false, proton_apparmor: true }),
  )
  view.unmount()
})
