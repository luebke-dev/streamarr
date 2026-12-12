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

it('groups the face and direction buttons for layout changes but sends individual inputs', async () => {
  const view = mount(TouchGamepad, {
    global: { mocks: { $t: (key) => key } },
    props: { positions: { abxy: { x: 0.7, y: 0.3, size: 150 }, button14: { x: 0.2, y: 0.1 } } },
  })
  const face = view.get('[data-move="abxy"]')
  const pad = view.get('[data-move="dpad"]')
  expect(face.findAll('button')).toHaveLength(4)
  expect(pad.findAll('button')).toHaveLength(4)
  expect(face.find('[data-move]').exists()).toBe(false)
  expect(pad.element.style.left).toBe('20%')
  expect(view.findAll('button[data-move]')).toHaveLength(8)
  for (const [index, group] of [
    [0, face],
    [12, pad],
  ]) {
    const key = group.get('.key-' + index)
    key.element.setPointerCapture = vi.fn()
    await key.trigger('pointerdown', { pointerId: index + 1 })
    expect(view.emitted('input').at(-1)[0].buttons[index]).toBe(true)
  }
  expect(view.emitted('input').at(-1)[0].buttons[0]).toBe(true)
  view.unmount()
})

it('respects per-stick switches, a custom threshold and releases a disabled latch', async () => {
  const { view, left, right, axes } = pad()
  await view.setProps({ lockRight: false, lockRadius: 190 })
  await left.down()
  await left.move(0.8)
  expect(left.locked()).toBe(false)
  await left.move(1)
  await left.up()
  await right.down()
  await right.move(1.2)
  await right.up()
  expect(axes()).toEqual([1, 0, 0, 0])
  expect(right.locked()).toBe(false)
  await view.setProps({ lockLeft: false })
  expect(left.locked()).toBe(false)
  expect(axes()).toEqual([0, 0, 0, 0])
  view.unmount()
})

it('clears both latched sticks and pending touches on native background without disabling lock', async () => {
  const { view, left, right, axes } = pad()
  await left.down()
  await right.down()
  await left.move(0, -0.9)
  await right.move(0.9, 0)
  await left.up()
  expect(view.findAll('.locked')).toHaveLength(2)
  view.vm.reset()
  const count = view.emitted('input').length
  view.vm.reset()
  await right.move(0.9, 0)
  await right.up()
  expect(view.emitted('input')).toHaveLength(count)
  expect(axes()).toEqual([0, 0, 0, 0])
  expect(view.findAll('.locked')).toHaveLength(0)
  await left.down()
  await left.move(0, -0.9)
  await left.up()
  expect(left.locked()).toBe(true)
  view.unmount()
})
