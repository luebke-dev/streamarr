import { mount, flushPromises } from '@vue/test-utils'
import { it, expect, vi } from 'vitest'
import { QSelect } from 'quasar'
import MediaGameStreamingSettings from '../MediaGameStreamingSettings.vue'
import RunnerSettings from '../../game-runtimes/RunnerSettings.vue'
import WineVersionSelect from '../../game-runtimes/WineVersionSelect.vue'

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

it('inherits Wine, overrides just the game, resets it and drops the pin on Linux', async () => {
  const wine = {
    guid: 'wine',
    kind: 'wine',
    name: 'Wine Runner',
    runtime_profile: 'gow-app',
    is_builtin: true,
    env: { STREAMARR_WINE_VERSION: '11.23' },
    manifest: { wine_versions: ['bundled', '11.23', '11.16-staging'], default_wine: 'bundled' },
  }
  service.listRuntimes.mockResolvedValue([
    wine,
    { guid: 'b', name: 'Linux', kind: 'linux', is_builtin: true, runtime_profile: 'gow-app' },
  ])
  const env = { GAME_EXE: '/games/demo.exe', GAME_ARGS: '--keep' }
  const mediaItem = {
    guid: 'demo',
    media_type: 'games',
    extra_data: { coordinator: { profile: wine.name, env } },
  }
  const wrapper = mount(MediaGameStreamingSettings, {
    props: { mediaItem },
    global: { mocks: { $t: (v) => v } },
  })
  await flushPromises()
  const picker = wrapper.getComponent(WineVersionSelect)
  expect(picker.props('inherited')).toBe('11.23')
  expect(picker.props('versions')).toEqual(wine.manifest.wine_versions)
  expect(picker.props('modelValue')).toBeUndefined()
  const dropdown = picker.getComponent(QSelect)
  expect(dropdown.props('modelValue')).toBe('inherit')
  expect(dropdown.props('displayValue')).toBe('Wine 11.23')
  for (const version of ['11.23', '11.16-staging', 'bundled', 'inherit']) {
    dropdown.vm.$emit('update:modelValue', version)
    await flushPromises()
    expect(dropdown.props('modelValue')).toBe(version)
    expect(wrapper.vm.hasChanges).toBe(true)
    await wrapper.vm.save()
    const saved = service.updateMediaItem.mock.calls.at(-1)[1].extra_data.coordinator
    expect(saved).toEqual({
      profile: wine.name,
      env: version === 'inherit' ? env : { ...env, STREAMARR_WINE_VERSION: version },
    })
  }
  picker.vm.$emit('update:modelValue', '11.16-staging')
  await flushPromises()
  wrapper.vm.runtimeChoice = wrapper.vm.runtimeOptions.find((v) => v.kind === 'linux-game')
  await flushPromises()
  expect(wrapper.vm.gameEnv).toEqual(env)
  expect(wrapper.findComponent(WineVersionSelect).exists()).toBe(false)
  wrapper.unmount()
})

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
