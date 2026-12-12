import { mount } from '@vue/test-utils'
import { expect, it, vi } from 'vitest'
import TouchGamepad from 'src/components/TouchGamepad.vue'

it('tracks separate fingers and clears presses on cancellation and blur', async () => {
  const wrapper = mount(TouchGamepad, { global: { mocks: { $t: (key) => key } } })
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

it('latches each stick independently, releases on center, unlock, cancel and blur', async () => {
  const view = mount(TouchGamepad, { global: { mocks: { $t: (key) => key } } })
  const axes = () => view.emitted('input').at(-1)[0].sticks
  const left = view.get('.left')
  const right = view.get('.right')
  for (const stick of [left, right]) {
    stick.element.setPointerCapture = vi.fn()
    stick.element.getBoundingClientRect = () => ({ left: 0, top: 0, width: 100, height: 100 })
  }
  async function press(stick, x, type = 'pointerup') {
    await stick.trigger('pointerdown', { pointerId: 1, clientX: x, clientY: 50 })
    await stick.trigger(type, { pointerId: 1 })
    await stick.trigger('lostpointercapture', { pointerId: 1 })
  }
  const lock = (stick) => stick.get('.stick-lock').trigger('pointerdown', { pointerId: 2 })
  await lock(left)
  await press(left, 65)
  await lock(right)
  await press(right, 20)
  expect(axes()).toEqual([0.5, 0, -1, 0])
  await press(left, 52)
  expect(axes()).toEqual([0, 0, -1, 0])
  await press(left, 90)
  await lock(right)
  expect(axes()).toEqual([1, 0, 0, 0])
  await press(left, 90, 'pointercancel')
  expect(axes()).toEqual([0, 0, 0, 0])
  await lock(right)
  await press(right, 80)
  window.dispatchEvent(new Event('blur'))
  expect(axes()).toEqual([0, 0, 0, 0])
  await press(right, 80)
  expect(axes()).toEqual([0, 0, 0, 0])
  view.unmount()
})
