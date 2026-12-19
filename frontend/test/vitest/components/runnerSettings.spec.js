import { mount, flushPromises } from '@vue/test-utils'
import { expect, it, vi } from 'vitest'
import {
  imageDefaults,
  limits,
  runnerFields,
  setOption,
  validLimits,
} from 'src/components/admin/runnerSettings'
import RunnerInventory from 'src/components/admin/RunnerInventory.vue'
const service = vi.hoisted(() => ({ getRunnerInventory: vi.fn() }))
vi.mock('src/services/gameRuntimesService', () => service)
vi.mock('vue-i18n', () => ({ useI18n: () => ({ t: (key) => key }) }))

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
  expect(runnerFields('steam', 'gow-steam').has('STEAM_STARTUP_FLAGS')).toBe(false)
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
