import { mount } from '@vue/test-utils'
import { expect, it, vi } from 'vitest'
import TouchGamepad from 'src/features/gaming/controllers/TouchGamepad.vue'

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

function cameraPad() {
  const view = mount(TouchGamepad, {
    props: { rightControl: 'swipe' },
    global: { mocks: { $t: (key) => key } },
  })
  const container = {
    setPointerCapture: vi.fn(),
    getBoundingClientRect: () => ({ left: 10, width: 800 }),
  }
  const point = (type, x, timeStamp, extra = {}, surface = true) =>
    view.vm.stickGesture(
      {
        type,
        clientX: x,
        clientY: 100,
        timeStamp,
        pointerType: 'touch',
        pointerId: 2,
        isPrimary: true,
        currentTarget: container,
        preventDefault: vi.fn(),
        ...extra,
      },
      surface,
    )
  const axes = () => view.emitted('input').at(-1)[0].sticks
  return { view, point, axes }
}

it('turns with the second finger while the left stick keeps moving', async () => {
  const { view, point, axes } = cameraPad()
  expect(view.find('.right').exists()).toBe(false)
  const stick = view.get('.left')
  stick.element.setPointerCapture = vi.fn()
  stick.element.getBoundingClientRect = () => ({ left: 0, top: 0, width: 100, height: 100 })
  await stick.trigger('pointerdown', { pointerId: 1, clientX: 50, clientY: 10 })
  expect(point('pointerdown', 450, 0, { isPrimary: false })).toBe(true)
  point('pointermove', 480, 16)
  expect(axes()).toEqual([0, -1, 1, 0])
  point('pointermove', 350, 32)
  expect(axes()).toEqual([0, -1, -1, 0])
  point('pointerup', 350, 35)
  expect(axes()).toEqual([0, -1, 0, 0])
  expect(view.emitted('toggle-toolbar')).toBeUndefined()
  view.unmount()
})

it('leaves buttons, left side and taps alone, releases on idle and cancellation', async () => {
  vi.useFakeTimers()
  const { view, point, axes } = cameraPad()
  try {
    expect(point('pointerdown', 400, 0)).toBe(false)
    expect(point('pointerdown', 510, 0, {}, false)).toBe(false)
    expect(point('pointerdown', 510, 0, { pointerType: 'mouse' })).toBe(false)
    point('pointerdown', 510, 0)
    point('pointerup', 511, 80)
    expect(view.emitted('toggle-toolbar')).toHaveLength(1)
    expect(view.emitted('input')).toBeUndefined()
    point('pointerdown', 510, 100)
    point('pointermove', 510, 115, { clientY: 120 })
    expect(axes()).toEqual([0, 0, 0, 1])
    vi.advanceTimersByTime(51)
    expect(axes()).toEqual([0, 0, 0, 0])
    point('pointermove', 550, 180)
    point('pointercancel', 550, 190)
    expect(axes()).toEqual([0, 0, 0, 0])
    point('pointerdown', 500, 200)
    point('pointermove', 550, 210)
    await view.setProps({ rightControl: 'stick' })
    expect(axes()).toEqual([0, 0, 0, 0])
    expect(view.find('.right').exists()).toBe(true)
  } finally {
    view.unmount()
    vi.useRealTimers()
  }
})

it('responds to shorter strokes above 3× and caps full stick travel', async () => {
  const { view, point, axes } = cameraPad()
  try {
    await view.setProps({ speed: 3 })
    point('pointerdown', 510, 0)
    point('pointermove', 514, 40)
    expect(view.emitted('input')).toBeUndefined()
    point('pointermove', 516, 50)
    expect(axes()[2]).toBeCloseTo(18 / 32.5)
    point('pointerup', 516, 55)
    await view.setProps({ speed: 10 })
    point('pointerdown', 510, 100)
    point('pointermove', 514, 140)
    expect(axes()).toEqual([0, 0, 1, 0])
    point('pointermove', 524, 150, { clientY: 110 })
    expect(Math.hypot(...axes().slice(2))).toBeCloseTo(1)
    point('pointerup', 524, 151)
    expect(axes()).toEqual([0, 0, 0, 0])
    expect(view.emitted('toggle-toolbar')).toBeUndefined()
  } finally {
    view.unmount()
  }
})

it('anchors a floating left stick to the touch, preserves camera input and releases a lock on tap', async () => {
  const { view, point, axes } = cameraPad()
  await view.setProps({ leftControl: 'floating' })
  view.element.getBoundingClientRect = () => ({ left: 10, top: 54 })
  const stick = view.get('.stick.left')
  stick.element.getBoundingClientRect = () => ({ width: 100 })
  expect(stick.element.style.visibility).toBe('hidden')
  expect(point('pointerdown', 150, 0, {}, false)).toBe(false)
  expect(point('pointerdown', 150, 0)).toBe(true)
  await view.vm.$nextTick()
  expect(stick.element.style.left).toBe('140px')
  expect(stick.element.style.top).toBe('46px')
  expect(stick.element.style.visibility).toBe('visible')
  point('pointermove', 150, 10, { clientY: 60 })
  point('pointerdown', 510, 12, { pointerId: 3, isPrimary: false })
  point('pointermove', 540, 25, { pointerId: 3 })
  expect(axes()).toEqual([0, -1, 1, 0])
  point('pointerup', 150, 30, { clientY: 60 })
  expect(axes()).toEqual([0, 0, 1, 0])
  await view.vm.$nextTick()
  expect(stick.element.style.visibility).toBe('hidden')
  point('pointerup', 540, 35, { pointerId: 3 })
  point('pointerdown', 250, 50)
  point('pointermove', 335, 60)
  point('pointerup', 335, 65)
  await view.vm.$nextTick()
  expect(axes()).toEqual([1, 0, 0, 0])
  expect(stick.classes()).toContain('locked')
  expect(stick.element.style.left).toBe('240px')
  point('pointerdown', 50, 70)
  point('pointerup', 50, 80)
  expect(axes()).toEqual([0, 0, 0, 0])
  expect(view.emitted('toggle-toolbar')).toBeUndefined()
  view.unmount()
})

it('handles simultaneous swipes with independent sensitivity, idle timers and cancellation', async () => {
  vi.useFakeTimers()
  const { view, point, axes } = cameraPad()
  try {
    await view.setProps({ leftControl: 'swipe', movementSpeed: 10, speed: 1 })
    expect(view.find('.left').exists()).toBe(false)
    point('pointerdown', 150, 0)
    point('pointermove', 154, 40)
    expect(axes()).toEqual([1, 0, 0, 0])
    vi.advanceTimersByTime(35)
    point('pointerdown', 510, 45, { pointerId: 3 })
    point('pointermove', 503, 75, { pointerId: 3 })
    expect(axes()[2]).toBeCloseTo(-7 / 19.5)
    vi.advanceTimersByTime(16)
    expect(axes()[0]).toBe(0)
    expect(axes()[2]).toBeLessThan(0)
    point('pointercancel', 503, 95, { pointerId: 3 })
    expect(axes()).toEqual([0, 0, 0, 0])
    point('pointermove', 450, 110)
    expect(axes()).toEqual([1, 0, 0, 0])
    window.dispatchEvent(new Event('blur'))
    expect(axes()).toEqual([0, 0, 0, 0])
  } finally {
    view.unmount()
    vi.useRealTimers()
  }
})

it('keeps held and locked sticks visible independently of other idle controls', async () => {
  const { view, left } = pad()
  await view.setProps({ fade: true })
  expect(view.classes()).toContain('fade-idle')
  await left.down(0.2, 0)
  expect(view.get('.left').classes()).toContain('held')
  expect(view.get('.right').classes()).not.toContain('held')
  await left.move(1, 0)
  await left.up()
  expect(view.get('.left').classes()).not.toContain('held')
  expect(left.locked()).toBe(true)
  await view.setProps({ fade: false })
  expect(view.classes()).not.toContain('fade-idle')
  view.unmount()
})
