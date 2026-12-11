import { mount } from '@vue/test-utils'
import { expect, it, vi } from 'vitest'
import TouchGamepad from 'src/components/TouchGamepad.vue'

it('tracks separate fingers and clears presses on cancellation and blur', async () => {
  const wrapper = mount(TouchGamepad)
  const state = () => wrapper.emitted('input').at(-1)[0]
  const stick = wrapper.get('.left')
  const trigger = wrapper.get('.key-7')
  for (const control of [stick, trigger]) control.element.setPointerCapture = vi.fn()
  stick.element.getBoundingClientRect = () => ({ left: 0, top: 0, width: 100, height: 100 })
  await stick.trigger('pointerdown', { pointerId: 1, clientX: 90, clientY: 50 })
  await trigger.trigger('pointerdown', { pointerId: 2 })
  expect(state().sticks).toEqual([1, 0, 0, 0])
  expect(state().triggers).toEqual([0, 255])
  await trigger.trigger('pointercancel', { pointerId: 2 })
  expect(state().sticks).toEqual([1, 0, 0, 0])
  expect(state().triggers).toEqual([0, 0])
  window.dispatchEvent(new Event('blur'))
  expect(state().sticks).toEqual([0, 0, 0, 0])
  wrapper.unmount()
})
