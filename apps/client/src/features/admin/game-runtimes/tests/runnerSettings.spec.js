import { mount, flushPromises } from '@vue/test-utils'
import { expect, it, vi } from 'vitest'
import {
  imageDefaults,
  gameKinds,
  gameRuntimeEnv,
  limits,
  runnerFields,
  setOption,
  validLimits,
} from 'src/features/admin/game-runtimes/runnerSettings'
import RunnerInventory from 'src/features/admin/coordinator/RunnerInventory.vue'
import RunnerDefaults from 'src/features/admin/coordinator/RunnerDefaults.vue'
const service = vi.hoisted(() => ({ getRunnerInventory: vi.fn(), saveRunnerSettings: vi.fn() }))
vi.mock('src/features/admin/game-runtimes/gameRuntimesService', () => service)
vi.mock('vue-i18n', () => ({ useI18n: () => ({ t: (key) => key }) }))

const settings = {
  revision: 3,
  stun_server: '',
  turn_server: 'turn:relay.example.org:3478',
  turn_username: 'player',
  turn_password_set: true,
  gow_compositor: 'gamescope',
  gow_image: 'registry.example.org/base:latest',
  max_sessions_global: 0,
  max_sessions_per_user: 0,
  reconnect_grace_secs: 3600,
  twitch_grace_secs: 3600,
  session_timeout_secs: 3600,
  ws_ticket_ttl_secs: 120,
}

it('offers Vulkan in launch defaults and deduplicates per-device encoders', async () => {
  const wrapper = mount(RunnerDefaults, {
    props: {
      settings: { ...settings, prefer_vulkan: false },
      vulkanEncoders: ['vulkanh264enc', 'vulkanh264device1enc', 'vulkanav1enc'],
    },
  })
  expect(wrapper.vm.codecs).toEqual(['H.264', 'AV1'])
  expect(wrapper.text()).not.toContain('runner.vulkanFound')
  await wrapper.get('[data-section="hostDefaults"]').trigger('click')
  await flushPromises()
  expect(document.querySelector('.runner-dialog')?.textContent).toContain('runner.vulkanFound')
  expect(wrapper.vm.dirty).toBe(false)
  wrapper.vm.form.prefer_vulkan = true
  expect(wrapper.vm.body.prefer_vulkan).toBe(true)
  expect(wrapper.vm.dirty).toBe(true)
  wrapper.unmount()
})

it('keeps new options out of writes to an older runner', async () => {
  const wrapper = mount(RunnerDefaults, {
    props: { settings: { ...settings, prefer_vulkan: null } },
  })
  await wrapper.get('[data-section="hostDefaults"]').trigger('click')
  await flushPromises()
  const content = document.querySelector('.runner-dialog')?.textContent
  expect(content).toContain('runner.hostHelp')
  expect(content).not.toContain('runner.vulkanHelp')
  expect(wrapper.vm.body).not.toHaveProperty('prefer_vulkan')
  expect(wrapper.vm.dirty).toBe(false)
  wrapper.unmount()
})

it('keeps each host dialog scoped and clears discarded TURN credentials', async () => {
  const wrapper = mount(RunnerDefaults, { props: { settings } })
  await wrapper.get('[data-section="network"]').trigger('click')
  await flushPromises()
  const dialog = () => document.querySelector('.runner-dialog')
  expect(dialog().querySelector('input[type=password]')).toBeTruthy()
  expect(dialog().querySelector('input[type=number]')).toBeNull()
  wrapper.vm.password = 'discard-me'
  wrapper.vm.form.turn_username = 'changed'
  await flushPromises()
  expect(wrapper.emitted('editing').at(-1)).toEqual([true])
  wrapper.vm.close()
  await flushPromises()
  expect(wrapper.vm.password).toBe('')
  expect(wrapper.vm.body.turn_username).toBe(settings.turn_username)
  expect(wrapper.emitted('editing').at(-1)).toEqual([false])
  wrapper.unmount()
})

it('sends changes without a password placeholder and renders the new limits', async () => {
  service.getRunnerInventory.mockResolvedValueOnce({ settings, apps: [] })
  const wrapper = mount(RunnerInventory)
  await flushPromises()
  const form = wrapper.findComponent(RunnerDefaults).vm
  expect(form.dirty).toBe(false)
  form.form.max_sessions_global = 4
  expect(form.body).not.toHaveProperty('turn_password_set')
  expect(form.body).not.toHaveProperty('turn_password')
  const updated = { ...settings, max_sessions_global: 4, revision: 4 }
  service.saveRunnerSettings.mockResolvedValueOnce(updated)
  await form.save()
  await flushPromises()
  expect(wrapper.vm.data.max_sessions).toBe(4)
  expect(form.form.revision).toBe(4)
  expect(form.dirty).toBe(false)
  wrapper.unmount()
})

it('can persist inherited settings once without entering the existing TURN password', async () => {
  const updated = { ...settings, revision: 1 }
  const wrapper = mount(RunnerDefaults, { props: { settings: { ...settings, revision: 0 } } })
  expect(wrapper.vm.dirty).toBe(false)
  expect(wrapper.vm.canSave).toBe(true)
  service.saveRunnerSettings.mockClear().mockResolvedValueOnce(updated)
  await wrapper.vm.save()
  expect(service.saveRunnerSettings.mock.lastCall[0]).not.toHaveProperty('turn_password')
  expect(wrapper.emitted('saved')[0]).toEqual([updated])
  await wrapper.setProps({ settings: updated })
  expect(wrapper.vm.canSave).toBe(false)
  await wrapper.vm.save()
  expect(service.saveRunnerSettings).toHaveBeenCalledTimes(1)
  wrapper.unmount()
})

it('guards credentials, clearing, timer order and stale writes', async () => {
  const wrapper = mount(RunnerDefaults, { props: { settings } })
  const vm = wrapper.vm
  vm.form.turn_server = 'turn:other.example.org:3478'
  expect(vm.problem).toBe('credentialPair')
  vm.password = 'new-value'
  expect(vm.body.turn_password).toBe('new-value')
  vm.relay = false
  expect(vm.body.turn_username).toBe('')
  expect(vm.body.turn_server).toBe('')
  expect(vm.body).not.toHaveProperty('turn_password')
  vm.form.reconnect_grace_secs = 600
  expect(vm.problem).toBe('order')
  vm.form.twitch_grace_secs = 300
  vm.form.ws_ticket_ttl_secs = 0
  expect(vm.problem).toBe('range')
  vm.form.ws_ticket_ttl_secs = 30
  expect(vm.problem).toBe('')
  service.saveRunnerSettings.mockClear().mockRejectedValueOnce({ response: { status: 409 } })
  await vm.save()
  expect(vm.issue).toBe('stale')
  expect(vm.password).toBe('')
  await vm.save()
  expect(service.saveRunnerSettings).toHaveBeenCalledTimes(1)
  wrapper.unmount()
})

it('preserves custom options and restores inheritance when cleared', () => {
  const original = { CUSTOM: '1' }
  const override = setOption(original, 'STREAMARR_CPU_MILLIS', '2.75', 1000)
  expect(override.STREAMARR_CPU_MILLIS).toBe('2750')
  expect(setOption(override, 'STREAMARR_CPU_MILLIS', null)).toEqual(original)
  expect(original).toEqual({ CUSTOM: '1' })
})
it.each(limits)('validates %s at the limits', (key, label, min, max) => {
  for (const n of [min, max]) expect(validLimits({ [key]: String(n) })).toBe(true)
  for (const n of [min - 1, max + 1, 2.5, 'NaN', ''])
    expect(validLimits({ [key]: String(n) })).toBe(false)
})
it('only manages supported options and preserves existing custom launcher fields', () => {
  expect(runnerFields('wine', 'gow-app').has('GAME_EXE')).toBe(true)
  expect(runnerFields('retroarch', 'gow-app').has('RETRO_CORE')).toBe(true)
  expect(runnerFields('steam', 'none').has('STEAM_STARTUP_FLAGS')).toBe(false)
  for (const kind of ['steam']) {
    expect(runnerFields(kind, 'gow-app').has('STREAMARR_GE_PROTON')).toBe(true)
  }
  for (const kind of ['wine', 'linux', 'store-wine', 'retroarch']) {
    expect(runnerFields(kind, 'gow-app').has('STREAMARR_GE_PROTON')).toBe(false)
  }
  const fields = runnerFields('custom', 'gow-app', { GAME_ARGS: '', OTHER: 'x' })
  expect(fields.has('GAME_ARGS')).toBe(true)
  expect(fields.has('OTHER')).toBe(false)
})
it('renders host limits and handles an older server without stale values', async () => {
  service.getRunnerInventory
    .mockResolvedValueOnce({ runtime: 'docker', cpu_millis: 3750, apps: [] })
    .mockRejectedValueOnce(new Error())
  const wrapper = mount(RunnerInventory)
  await flushPromises()
  expect(wrapper.text()).toContain('3.75')
  await wrapper.vm.load()
  expect(wrapper.text()).toContain('runner.unavailable')
  expect(wrapper.text()).not.toContain('3.75')
  wrapper.unmount()
})
it('recognizes built-in runner tags without copying paths or credentials', () => {
  const defaults = { kind: 'steam', runtime_profile: 'gow-app', state_scope: 'user' }
  const row = {
    ...defaults,
    is_builtin: true,
    docker_image: 'registry.example:5000/steam:latest',
    env: { CUSTOM: 'private' },
  }
  const name = 'registry.example:5000/steam:v2'
  expect(imageDefaults(name, [row])).toEqual(defaults)
  expect(imageDefaults(name, [row, row])).toEqual({})
  expect(imageDefaults('other.example/steam:v2', [row])).toEqual({})
  expect(imageDefaults(name, [{ ...row, is_builtin: false }])).toEqual({})
})

it('adapts host diagnostics to the runner and explains missing Docker access', async () => {
  const values = { ...settings, hostname: 'Games', dump_container_logs: false }
  service.getRunnerInventory.mockResolvedValueOnce({
    runtime: 'Docker',
    runtime_available: false,
    settings: values,
    apps: [],
  })
  const wrapper = mount(RunnerInventory)
  await flushPromises()
  expect(wrapper.text()).toContain('runner.needsDocker')
  await wrapper.setProps({ gaming: false })
  expect(wrapper.text()).not.toContain('runner.needsDocker')
  expect(wrapper.find('.metrics').exists()).toBe(false)
  // Host settings must remain editable for a media-only runner.
  expect(wrapper.text()).toContain('Games')
  const vm = wrapper.findComponent(RunnerDefaults).vm
  vm.form.hostname = '  '
  expect(vm.canSave).toBe(false)
  vm.form.hostname = 'Studio'
  vm.form.dump_container_logs = true
  expect(vm.canSave).toBe(true)
  expect(vm.body).toMatchObject({ hostname: 'Studio', dump_container_logs: true })
  wrapper.unmount()
})

it('offers a separate execution choice without creating another Linux profile', () => {
  const linux = {
    kind: 'linux',
    is_builtin: true,
    manifest: { proton_versions: ['default', 'older'] },
  }
  expect(gameKinds(linux)).toEqual(['linux-game', 'proton-game'])
  expect(gameKinds({ ...linux, is_builtin: false })).toEqual(['linux'])
  expect(gameKinds({ ...linux, launcher: 'steam' })).toEqual(['linux'])
  expect(gameKinds({ ...linux, kind: 'wine' })).toEqual(['wine-game'])
  const initial = { GAME_EXE: '/data/Game.exe', CUSTOM: '1' }
  const enabled = gameRuntimeEnv(initial, 'proton-game')
  expect(enabled).toEqual({ ...initial, STREAMARR_GE_PROTON: '1' })
  const pin = { ...enabled, STREAMARR_PROTON_VERSION: 'older', STREAMARR_GAME_WORKSPACE: '1' }
  expect(gameRuntimeEnv(pin, 'linux-game')).toEqual(initial)
  expect(gameRuntimeEnv(pin, 'linux-game', enabled)).toEqual({
    ...initial,
    STREAMARR_GE_PROTON: '0',
  })
  expect(gameRuntimeEnv(pin, 'wine-game')).toEqual({ ...initial, STREAMARR_GAME_WORKSPACE: '1' })
  expect(runnerFields('proton-game', 'gow-app')).toContain('STREAMARR_PROTON_VERSION')
  expect(runnerFields('proton-game', 'gow-app')).not.toContain('WINEPREFIX')
  expect(runnerFields('wine-game', 'gow-app')).toContain('WINEDLLOVERRIDES')
  expect(runnerFields('wine-game', 'gow-app')).toContain('DXVK_ENABLE_NVAPI')
  expect(runnerFields('store-wine', 'gow-app')).not.toContain('GAME_WORKING_DIR')
  expect(runnerFields('steam-game', 'gow-app')).not.toContain('STREAMARR_PROTON_VERSION')
})
