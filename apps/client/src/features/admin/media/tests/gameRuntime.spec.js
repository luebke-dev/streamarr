import { mount, flushPromises } from '@vue/test-utils'
import { it, expect, vi } from 'vitest'
import MediaGameStreamingSettings from '../MediaGameStreamingSettings.vue'
import RunnerSettings from '../../game-runtimes/RunnerSettings.vue'

const service = vi.hoisted(() => ({
  listRuntimes: vi.fn(),
  updateMediaItem: vi.fn(),
  notify: vi.fn(),
}))
vi.mock('src/features/admin/game-runtimes/gameRuntimesService', () => service)
vi.mock('src/features/library/mediaApi', () => ({
  MediaTypes: { GAMES: 'games' },
  updateMediaItem: service.updateMediaItem,
}))
vi.mock('vue-i18n', () => ({ useI18n: () => ({ t: (v) => v }) }))
vi.mock('quasar', async (importOriginal) => ({
  ...(await importOriginal()),
  useQuasar: () => ({ notify: service.notify }),
}))

it('round trips a per-game GE version through a single Linux runner', async () => {
  const manifest = { proton_versions: ['new', 'known'], default_proton: 'new' }
  const linux = {
    guid: 'a',
    kind: 'linux',
    name: 'default-linux',
    is_builtin: true,
    manifest,
    runtime_profile: 'gow-app',
    env: { STREAMARR_PROTON_VERSION: 'new' },
  }
  service.listRuntimes.mockResolvedValue([
    linux,
    { guid: 'b', kind: 'wine', name: 'wine', is_builtin: true, runtime_profile: 'gow-app' },
  ])
  const env = {
    STREAMARR_GE_PROTON: '1',
    STREAMARR_PROTON_VERSION: 'known',
    GAME_EXE: '/opt/game/play.exe',
  }
  const props = {
    mediaItem: {
      guid: 'g',
      media_type: 'games',
      extra_data: { another: 5, coordinator: { profile: linux.name, env } },
    },
  }
  const wrapper = mount(MediaGameStreamingSettings, { props, global: { mocks: { $t: (v) => v } } })
  await flushPromises()
  const vm = wrapper.vm
  expect(vm.runtimeChoice.kind).toBe('proton-game')
  expect(vm.runtimeOptions).toHaveLength(3)
  const settings = wrapper.getComponent(RunnerSettings)
  expect(settings.vm.extras).toContain('STREAMARR_PROTON_VERSION')
  expect(settings.vm.hint('STREAMARR_PROTON_VERSION')).toBe('new')
  settings.vm.update('STREAMARR_PROTON_VERSION', null)
  await wrapper.vm.$nextTick()
  expect(vm.hasChanges).toBe(true)
  await vm.save()
  const saved = service.updateMediaItem.mock.calls.at(-1)[1].extra_data
  expect(saved).toEqual({
    another: 5,
    coordinator: {
      profile: linux.name,
      env: { STREAMARR_GE_PROTON: '1', GAME_EXE: '/opt/game/play.exe' },
    },
  })
  vm.runtimeChoice = vm.runtimeOptions.find((v) => v.kind === 'wine-game')
  await wrapper.vm.$nextTick()
  expect(vm.gameEnv).toEqual({ GAME_EXE: '/opt/game/play.exe' })
  expect(settings.vm.extras).not.toContain('STREAMARR_PROTON_VERSION')
  expect(settings.vm.extras).toContain('WINEPREFIX')
  vm.runtimeChoice = null
  expect(vm.runtime).toBeNull()
  wrapper.unmount()
})
