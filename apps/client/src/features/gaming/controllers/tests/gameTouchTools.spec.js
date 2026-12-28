import { mount, flushPromises } from '@vue/test-utils'
import { expect, it, vi } from 'vitest'
import TouchKeyboard from 'src/features/gaming/controllers/TouchKeyboard.vue'
import TouchTrackpad from 'src/features/gaming/controllers/TouchTrackpad.vue'

vi.mock('src/shared/session/auth', () => ({
  useAuthStore: () => ({ fetchGamingPreferences: async () => ({ keyboard_layout: 'de' }) }),
}))

it('sends German physical keys, releases modifiers and keeps no typed text', async () => {
  const view = mount(TouchKeyboard)
  await flushPromises()
  const tap = (label) =>
    view
      .findAll('button')
      .find((b) => b.text() === label)
      .trigger('click')
  await tap('z')
  await tap('@')
  await tap('⇧')
  await tap('A')
  await tap('b')
  expect(view.emitted('key')).toEqual([
    ['KeyY', true],
    ['KeyY', false],
    ['AltRight', true],
    ['KeyQ', true],
    ['KeyQ', false],
    ['AltRight', false],
    ['ShiftLeft', true],
    ['KeyA', true],
    ['KeyA', false],
    ['ShiftLeft', false],
    ['KeyB', true],
    ['KeyB', false],
  ])
  expect(view.find('input,textarea').exists()).toBe(false)
  view.unmount()
})

it('uses the setup session layout even when the player prefers a different one', async () => {
  const view = mount(TouchKeyboard, { props: { fixedLayout: 'us' } })
  await flushPromises()
  const key = (label) => view.findAll('button').find((b) => b.text() === label)
  expect(key('US').element.disabled).toBe(true)
  await key('z').trigger('click')
  await key('@').trigger('click')
  expect(view.emitted('key')).toEqual([
    ['KeyZ', true],
    ['KeyZ', false],
    ['ShiftLeft', true],
    ['Digit2', true],
    ['Digit2', false],
    ['ShiftLeft', false],
  ])
  view.unmount()
})

it('allows dragging with a second finger and clears a held mouse button on blur', async () => {
  const view = mount(TouchTrackpad)
  const surface = view.get('.surface')
  const right = view.findAll('button')[1]
  for (const el of [surface, right]) el.element.setPointerCapture = vi.fn()
  await right.trigger('pointerdown', { pointerId: 1 })
  await surface.trigger('pointerdown', { pointerId: 2, clientX: 10, clientY: 20 })
  await surface.trigger('pointermove', { pointerId: 2, clientX: 40, clientY: 15 })
  await surface.trigger('pointerup', { pointerId: 2 })
  window.dispatchEvent(new Event('blur'))
  expect(view.emitted('move')).toEqual([
    [30 * window.devicePixelRatio, -5 * window.devicePixelRatio],
  ])
  expect(view.emitted('button')).toEqual([
    [2, true],
    [2, false],
  ])
  await surface.trigger('pointerdown', { pointerId: 3, clientX: 1, clientY: 2 })
  await surface.trigger('pointerup', { pointerId: 3 })
  expect(view.emitted('button').slice(-2)).toEqual([
    [0, true],
    [0, false],
  ])
  view.unmount()
})
