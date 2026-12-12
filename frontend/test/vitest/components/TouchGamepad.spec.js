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

function pad() {
  const view = mount(TouchGamepad, { global: { mocks: { $t: (key) => key } } })
  function finger(side, pointerId, width) {
    const stick = view.get('.' + side)
    stick.element.setPointerCapture = vi.fn()
    stick.element.getBoundingClientRect = () => ({ left: 10, top: 20, width, height: width })
    const point = (type, x = 0, y = 0) =>
      stick.trigger(type, {
        pointerId,
        clientX: 10 + width * (0.5 + x),
        clientY: 20 + width * (0.5 + y),
      })
    return {
      down: (x, y) => point('pointerdown', x, y),
      move: (x, y) => point('pointermove', x, y),
      up: async () => {
        await point('pointerup')
        await point('lostpointercapture')
      },
      cancel: () => point('pointercancel'),
      locked: () => stick.classes().includes('locked'),
    }
  }
  return {
    view,
    left: finger('left', 1, 100),
    right: finger('right', 2, 160),
    axes: () => view.emitted('input').at(-1)[0].sticks,
  }
}

it('allows full travel inside the rim and cancels a latch by pulling back', async () => {
  const { view, left, axes } = pad()
  await left.down()
  await left.move(0.45)
  expect(axes()[0]).toBe(1)
  await left.up()
  expect(axes()).toEqual([0, 0, 0, 0])
  await left.down()
  await left.move(0.74)
  expect(left.locked()).toBe(false)
  expect(view.find('.mdi-lock').exists()).toBe(false)
  await left.move(0.75)
  expect(view.find('.left .mdi-lock').exists()).toBe(true)
  expect(left.locked()).toBe(true)
  await left.move(0.7)
  expect(left.locked()).toBe(true)
  await left.move(0.65)
  expect(view.find('.mdi-lock').exists()).toBe(false)
  expect(left.locked()).toBe(false)
  await left.up()
  expect(axes()).toEqual([0, 0, 0, 0])
  view.unmount()
})

it('latches both sticks independently past their own radii and releases on tap or blur', async () => {
  const { view, left, right, axes } = pad()
  await left.down()
  await right.down()
  await left.move(0, -0.8)
  await right.move(0.55, 0.55)
  await left.up()
  await right.up()
  expect(view.findAll('.mdi-lock')).toHaveLength(2)
  expect(axes()[1]).toBe(-1)
  expect(axes()[2]).toBeCloseTo(Math.SQRT1_2)
  await right.down(-0.35)
  expect(axes()).toEqual([0, -1, 0, 0])
  await right.up()
  expect(right.locked()).toBe(false)
  window.dispatchEvent(new Event('blur'))
  expect(axes()).toEqual([0, 0, 0, 0])
  await left.down()
  await left.move(0.8)
  await left.cancel()
  expect(axes()).toEqual([0, 0, 0, 0])
  expect(left.locked()).toBe(false)
  view.unmount()
})
