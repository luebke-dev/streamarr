import { mount } from '@vue/test-utils'
import { it, expect, vi } from 'vitest'
import TouchGamepad from 'src/features/gaming/controllers/TouchGamepad.vue'
import { sector } from 'src/features/gaming/controllers/touchActions'

function setup(preview = false, right = 'Space') {
  const positions = {
    'action-a': { items: [{ code: 'Digit1', mods: ['ShiftLeft'] }] },
    'action-b': { items: [{ code: 'Digit2', mods: ['ShiftLeft'] }] },
    'action-wheel': {
      name: 'Skills',
      items: ['KeyB', right, 'Tab', 'KeyV'].map((code) => ({ code })),
    },
  }
  const view = mount(TouchGamepad, {
    props: { positions, preview },
    global: { mocks: { $t: (k) => k } },
  })
  const buttons = view.findAll('.custom-action')
  for (const b of buttons) {
    b.element.setPointerCapture = vi.fn()
    Object.defineProperty(b.element, 'offsetParent', {
      value: { getBoundingClientRect: () => ({ left: 0, top: 0, width: 800, height: 400 }) },
    })
  }
  function finger(index, type, x = 400, y = 200) {
    return buttons[index].trigger('pointer' + type, {
      pointerId: index + 1,
      clientX: x,
      clientY: y,
    })
  }
  return { view, finger }
}
it('holds a modifier until its last user releases it, including on blur', async () => {
  const { view, finger } = setup()
  await finger(0, 'down')
  await finger(1, 'down')
  await finger(0, 'up')
  window.dispatchEvent(new Event('blur'))
  expect(view.emitted('key')).toEqual([
    ['ShiftLeft', true],
    ['Digit1', true],
    ['Digit2', true],
    ['Digit1', false],
    ['Digit2', false],
    ['ShiftLeft', false],
  ])
  view.unmount()
})
it('only sends the selected action on release and cancels in the middle or on interruption', async () => {
  const { view, finger } = setup()
  for (const end of ['cancel', 'up']) {
    await finger(2, 'down')
    await finger(2, 'move', 480)
    expect(view.get('.chosen').text()).toBe('Space')
    await finger(2, end)
  }
  expect(view.emitted('key')).toBeUndefined()
  await finger(2, 'down')
  await finger(2, 'move', 480)
  await finger(2, 'up', 480)
  expect(view.emitted('key')).toEqual([
    ['Space', true],
    ['Space', false],
  ])
  expect(view.find('.wheel').exists()).toBe(false)
  view.unmount()
})
it('previews buttons and wheels without sending keys and measures shifted wheels at screen edges', async () => {
  const { view, finger } = setup(true)
  const jump = view.get('.key-0')
  jump.element.setPointerCapture = vi.fn()
  await jump.trigger('pointerdown', { pointerId: 8 })
  await jump.trigger('pointerup', { pointerId: 8 })
  expect(view.emitted('input')).toBeUndefined()
  await finger(0, 'down')
  await finger(0, 'up')
  await finger(2, 'down', 15, 15)
  await finger(2, 'move', 116, 30)
  expect(view.get('.chosen').text()).toBe('B')
  await finger(2, 'up', 116, 30)
  expect(view.emitted('key')).toBeUndefined()
  view.unmount()
})
it('maps all twelve directions clockwise from the top', () => {
  for (let i = 0; i < 12; i++) {
    const angle = (i * Math.PI) / 6
    expect(sector(80 * Math.sin(angle), -80 * Math.cos(angle), 12)).toBe(i)
  }
})

it('pulses RT on a mixed wheel without releasing another held button or sending a key', async () => {
  vi.useFakeTimers()
  const { view, finger } = setup(false, 'Pad7')
  try {
    const a = view.get('.key-0')
    a.element.setPointerCapture = vi.fn()
    await a.trigger('pointerdown', { pointerId: 6 })
    await finger(2, 'down')
    await finger(2, 'move', 480)
    expect(view.get('.chosen').text()).toBe('RT')
    await finger(2, 'up', 480)
    const state = () => view.emitted('input').at(-1)[0]
    expect(state().triggers).toEqual([0, 255])
    expect(state().buttons[0]).toBe(true)
    expect(state().buttons[7]).toBe(true)
    vi.advanceTimersByTime(100)
    expect(state().buttons[0]).toBe(true)
    expect(state().buttons[7]).toBe(false)
    expect(state().triggers).toEqual([0, 0])
    expect(view.emitted('key')).toBeUndefined()
    await finger(2, 'down')
    await finger(2, 'up', 400, 110)
    expect(view.emitted('key')).toEqual([
      ['KeyB', true],
      ['KeyB', false],
    ])
  } finally {
    view.unmount()
    vi.useRealTimers()
  }
})
it('keeps a button held past the end of a wheel pulse and cancels pending pulses on reset', async () => {
  vi.useFakeTimers()
  const { view, finger } = setup(false, 'Pad0')
  try {
    const a = view.get('.key-0')
    a.element.setPointerCapture = vi.fn()
    const state = () => view.emitted('input').at(-1)[0]
    await finger(2, 'down')
    await finger(2, 'up', 480)
    await a.trigger('pointerdown', { pointerId: 6 })
    vi.advanceTimersByTime(100)
    expect(state().buttons[0]).toBe(true)
    await a.trigger('pointerup', { pointerId: 6 })
    expect(state().buttons[0]).toBe(false)
    await finger(2, 'down')
    await finger(2, 'up', 480)
    view.vm.reset()
    expect(state().buttons[0]).toBe(false)
    expect(vi.getTimerCount()).toBe(0)
  } finally {
    view.unmount()
    vi.useRealTimers()
  }
})
it('does not send pad events in preview or on cancellation', async () => {
  for (const preview of [true, false]) {
    const { view, finger } = setup(preview, 'Pad13')
    await finger(2, 'down')
    await finger(2, 'move', 480)
    await finger(2, preview ? 'up' : 'cancel', 480)
    expect(view.emitted('input')).toBeUndefined()
    expect(view.emitted('key')).toBeUndefined()
    view.unmount()
  }
})

it.each([3, 500])('holds LT around Y for a %i ms finger tap', async (duration) => {
  vi.useFakeTimers()
  const { view, finger } = setup()
  try {
    const combo = { code: 'Pad6', mods: ['Pad3'] }
    await view.setProps({
      positions: { ...view.props('positions'), 'action-a': { items: [combo] } },
    })
    expect(view.findAll('.custom-action')[0].text()).toBe('LT+Y')
    const states = () => view.emitted('input').map(([s]) => [s.triggers[0], s.buttons[3]])
    await finger(0, 'down')
    vi.advanceTimersByTime(3)
    if (duration === 3) await finger(0, 'up')
    vi.advanceTimersByTime(56)
    expect(states()).toEqual([[255, false]])
    vi.advanceTimersByTime(1)
    expect(states().at(-1)).toEqual([255, true])
    vi.advanceTimersByTime(Math.max(duration, 160) - 61)
    expect(states().at(-1)).toEqual([255, true])
    vi.advanceTimersByTime(1)
    if (duration === 500) await finger(0, 'up')
    vi.advanceTimersByTime(59)
    expect(states().at(-1)).toEqual([255, false])
    vi.advanceTimersByTime(1)
    expect(states()).toEqual([
      [255, false],
      [255, true],
      [255, false],
      [0, false],
    ])
    expect(view.emitted('key')).toBeUndefined()
  } finally {
    view.unmount()
    vi.useRealTimers()
  }
})
it('never sends Y if a pending LT + Y touch is cancelled', async () => {
  vi.useFakeTimers()
  const { view, finger } = setup()
  try {
    await view.setProps({
      positions: {
        ...view.props('positions'),
        'action-a': { items: [{ code: 'Pad3', mods: ['Pad6'] }] },
      },
    })
    await finger(0, 'down')
    await finger(0, 'cancel')
    vi.advanceTimersByTime(500)
    expect(view.emitted('input').map(([s]) => [s.triggers[0], s.buttons[3]])).toEqual([
      [255, false],
      [0, false],
    ])
    expect(vi.getTimerCount()).toBe(0)
  } finally {
    view.unmount()
    vi.useRealTimers()
  }
})
it('shares a trigger across a held shortcut and wheel pulse', async () => {
  vi.useFakeTimers()
  const { view, finger } = setup()
  try {
    await view.setProps({
      positions: {
        ...view.props('positions'),
        'action-a': { items: [{ code: 'Pad2', mods: ['Pad6'] }] },
        'action-wheel': { items: [{ code: 'Pad3', mods: ['Pad6'] }, { code: 'Pad0' }] },
      },
    })
    await finger(0, 'down')
    await finger(2, 'down')
    await finger(2, 'up', 400, 110)
    const state = () => view.emitted('input').at(-1)[0]
    expect(state().buttons[3]).toBe(false)
    vi.advanceTimersByTime(60)
    expect(state().buttons[3]).toBe(true)
    vi.advanceTimersByTime(100)
    expect(state().buttons[3]).toBe(false)
    expect(state().buttons[2]).toBe(true)
    expect(state().triggers[0]).toBe(255)
    vi.advanceTimersByTime(60)
    await finger(0, 'cancel')
    expect(state().buttons.some(Boolean)).toBe(false)
    expect(state().triggers[0]).toBe(0)
  } finally {
    view.unmount()
    vi.useRealTimers()
  }
})

it('repeats a keyboard chord only after a tap and stops immediately during a press', async () => {
  vi.useFakeTimers()
  const { view, finger } = setup()
  try {
    await view.setProps({
      positions: {
        ...view.props('positions'),
        'action-a': { items: [{ code: 'KeyH', mods: ['ControlLeft'], repeatSeconds: 1.5 }] },
      },
    })
    await finger(0, 'down')
    await finger(0, 'cancel')
    vi.advanceTimersByTime(2000)
    expect(view.emitted('key')).toBeUndefined()
    await finger(0, 'down')
    await finger(0, 'up')
    expect(view.get('.repeating').text()).toContain('1.5 s')
    vi.advanceTimersByTime(1499)
    const cycle = [
      ['ControlLeft', true],
      ['KeyH', true],
      ['KeyH', false],
      ['ControlLeft', false],
    ]
    expect(view.emitted('key')).toEqual(cycle)
    vi.advanceTimersByTime(1)
    expect(view.emitted('key')).toHaveLength(6)
    await finger(0, 'down')
    await finger(0, 'up')
    vi.advanceTimersByTime(10000)
    expect(view.emitted('key')).toEqual([...cycle, ...cycle])
    expect(view.find('.repeating').exists()).toBe(false)
  } finally {
    view.unmount()
    vi.useRealTimers()
  }
})
it('repeats LT + X from the wheel and releases on interruption without resuming', async () => {
  vi.useFakeTimers()
  const { view, finger } = setup()
  try {
    await view.setProps({
      positions: {
        ...view.props('positions'),
        'action-wheel': {
          items: [{ code: 'Pad2', mods: ['Pad6'], repeatSeconds: 2 }, { code: 'Pad0' }],
        },
      },
    })
    await finger(2, 'down')
    await finger(2, 'up', 400, 110)
    const state = () => view.emitted('input').at(-1)[0]
    expect(state().triggers[0]).toBe(255)
    vi.advanceTimersByTime(220)
    expect(state().buttons.some(Boolean)).toBe(false)
    vi.advanceTimersByTime(1780)
    expect(state().triggers[0]).toBe(255)
    expect(state().buttons[2]).toBe(false)
    vi.advanceTimersByTime(60)
    expect(state().buttons[2]).toBe(true)
    await view.setProps({ actionsBlocked: true })
    expect(state().buttons.some(Boolean)).toBe(false)
    const n = view.emitted('input').length
    await view.setProps({ actionsBlocked: false })
    vi.advanceTimersByTime(6000)
    expect(view.emitted('input')).toHaveLength(n)
    expect(vi.getTimerCount()).toBe(0)
  } finally {
    view.unmount()
    vi.useRealTimers()
  }
})
it('never runs repeats in preview and stops all jobs on focus loss', async () => {
  vi.useFakeTimers()
  const { view, finger } = setup(true)
  try {
    await view.setProps({
      positions: {
        ...view.props('positions'),
        'action-a': { items: [{ code: 'Digit1', repeatSeconds: 0.25 }] },
      },
    })
    await finger(0, 'down')
    await finger(0, 'up')
    vi.advanceTimersByTime(1000)
    expect(view.emitted('key')).toBeUndefined()
    await view.setProps({ preview: false })
    await finger(0, 'down')
    await finger(0, 'up')
    window.dispatchEvent(new Event('blur'))
    vi.advanceTimersByTime(1000)
    expect(view.emitted('key')).toEqual([
      ['Digit1', true],
      ['Digit1', false],
    ])
    expect(vi.getTimerCount()).toBe(0)
  } finally {
    view.unmount()
    vi.useRealTimers()
  }
})

it('runs 30s LT+Y and 10s LT+B on one button, serializes collisions and stops both', async () => {
  vi.useFakeTimers()
  const { view, finger } = setup()
  try {
    await view.setProps({
      positions: {
        ...view.props('positions'),
        'action-a': {
          script: true,
          icon: 'sword',
          items: [
            { code: 'Pad3', mods: ['Pad6'], repeatSeconds: 30 },
            { code: 'Pad1', mods: ['Pad6'], repeatSeconds: 10 },
          ],
        },
      },
    })
    expect(view.find('.mdi-sword').exists()).toBe(true)
    await finger(0, 'down')
    await finger(0, 'up')
    const inputs = () => view.emitted('input').map(([input]) => input)
    const codes = () =>
      inputs()
        .filter((s) => s.buttons[1] || s.buttons[3])
        .map((s) => (s.buttons[1] ? 'B' : 'Y'))
    vi.advanceTimersByTime(9999)
    expect(codes()).toEqual(['Y', 'B'])
    vi.advanceTimersByTime(20000)
    expect(codes()).toEqual(['Y', 'B', 'B', 'B'])
    vi.advanceTimersByTime(500)
    expect(codes()).toEqual(['Y', 'B', 'B', 'B', 'Y', 'B'])
    for (const s of inputs()) {
      if (s.buttons[1] || s.buttons[3]) expect(s.triggers[0]).toBe(255)
      expect(s.buttons[1] && s.buttons[3]).toBe(false)
    }
    await finger(0, 'down')
    await finger(0, 'up')
    vi.advanceTimersByTime(60000)
    expect(codes()).toHaveLength(6)
    expect(vi.getTimerCount()).toBe(0)
  } finally {
    view.unmount()
    vi.useRealTimers()
  }
})
it('cancels the queued second action when the stream is interrupted', async () => {
  vi.useFakeTimers()
  const { view, finger } = setup()
  try {
    await view.setProps({
      positions: {
        ...view.props('positions'),
        'action-a': {
          script: true,
          items: [
            { code: 'KeyH', repeatSeconds: 5 },
            { code: 'KeyB', repeatSeconds: 2 },
          ],
        },
      },
    })
    await finger(0, 'down')
    await finger(0, 'up')
    vi.advanceTimersByTime(40)
    await view.setProps({ actionsBlocked: true })
    await view.setProps({ actionsBlocked: false })
    vi.advanceTimersByTime(10000)
    expect(view.emitted('key')).toEqual([
      ['KeyH', true],
      ['KeyH', false],
    ])
    expect(vi.getTimerCount()).toBe(0)
  } finally {
    view.unmount()
    vi.useRealTimers()
  }
})

it('queues WoW RT combinations with a full second after release and no catch-up bursts', async () => {
  vi.useFakeTimers()
  const { view, finger } = setup()
  try {
    await view.setProps({
      positions: {
        ...view.props('positions'),
        'action-a': {
          script: true,
          gapSeconds: 1,
          items: [2, 3, 1].map((n) => ({
            code: 'Pad' + n,
            mods: ['Pad7'],
            repeatSeconds: n === 2 ? 30 : 10,
          })),
        },
      },
    })
    await finger(0, 'down')
    await finger(0, 'up')
    const inputs = () => view.emitted('input')
    let count = 0,
      elapsed = 0
    for (const [time, index] of [
      [0, 2],
      [1220, 3],
      [2440, 1],
      [11220, 3],
      [12440, 1],
      [21220, 3],
      [22440, 1],
      [30000, 2],
      [31220, 3],
      [32440, 1],
    ]) {
      if (time) {
        vi.advanceTimersByTime(time - elapsed - 1)
        expect(inputs()).toHaveLength(count)
        vi.advanceTimersByTime(1)
      }
      expect(inputs().at(-1)[0].triggers[1]).toBe(255)
      vi.advanceTimersByTime(60)
      expect(inputs().at(-1)[0].buttons[index]).toBe(true)
      vi.advanceTimersByTime(160)
      expect(inputs().at(-1)[0].triggers[1]).toBe(0)
      count += 4
      expect(inputs()).toHaveLength(count)
      elapsed = time + 220
    }
    await finger(0, 'down')
    await finger(0, 'up')
    vi.advanceTimersByTime(60000)
    expect(inputs()).toHaveLength(count)
  } finally {
    view.unmount()
    vi.useRealTimers()
  }
})

it('keeps individual cooldowns and the release gap across WoW button toggles', async () => {
  vi.useFakeTimers()
  const { view, finger } = setup()
  const tap = async () => {
    await finger(0, 'down')
    await finger(0, 'up')
  }
  try {
    await view.setProps({
      positions: {
        ...view.props('positions'),
        'action-a': {
          script: true,
          gapSeconds: 1,
          items: [2, 3, 1].map((n) => ({
            code: 'Pad' + n,
            mods: ['Pad7'],
            repeatSeconds: n === 2 ? 30 : 10,
          })),
        },
      },
    })
    const pressed = () =>
      view
        .emitted('input')
        .map(([s]) => [2, 3, 1].find((i) => s.buttons[i]))
        .filter(Boolean)
    await tap()
    vi.advanceTimersByTime(220)
    await tap()
    expect(vi.getTimerCount()).toBe(0)
    await tap()
    vi.advanceTimersByTime(999)
    expect(view.emitted('input')).toHaveLength(4)
    vi.advanceTimersByTime(1781)
    expect(pressed()).toEqual([2, 3, 1])
    await tap()
    vi.advanceTimersByTime(9000)
    expect(vi.getTimerCount()).toBe(0)
    await tap()
    vi.advanceTimersByTime(60)
    expect(pressed()).toEqual([2, 3, 1, 3])
    vi.advanceTimersByTime(1220)
    expect(pressed()).toEqual([2, 3, 1, 3, 1])
    vi.advanceTimersByTime(16779)
    expect(pressed()).toEqual([2, 3, 1, 3, 1, 3, 1])
    vi.advanceTimersByTime(1)
    expect(pressed().at(-1)).toBe(2)
    await tap()
    vi.advanceTimersByTime(90000)
    await tap()
    vi.advanceTimersByTime(3000)
    expect(pressed().slice(8)).toEqual([2, 3, 1])
  } finally {
    view.unmount()
    vi.useRealTimers()
  }
})

it('draws a new 25–30s seal interval only when the main button fires', async () => {
  vi.useFakeTimers()
  const { view, finger } = setup()
  const draw = vi
    .spyOn(Math, 'random')
    .mockReturnValueOnce(0)
    .mockReturnValueOnce(0.99999)
    .mockReturnValue(0.5)
  try {
    await view.setProps({
      gcdSeconds: 1.5,
      positions: {
        ...view.props('positions'),
        'action-wheel': {
          items: [
            { code: 'Pad0', mods: ['Pad6'], repeatMinSeconds: 25, repeatSeconds: 30 },
            { code: 'Pad1' },
          ],
        },
      },
    })
    const select = async () => {
      await finger(2, 'down')
      await finger(2, 'up', 400, 110)
    }
    const hits = () => view.emitted('input').filter(([s]) => s.buttons[0]).length
    await select()
    vi.advanceTimersByTime(1000)
    expect(hits()).toBe(1)
    await select()
    vi.advanceTimersByTime(4000)
    await select()
    vi.advanceTimersByTime(20059)
    expect(hits()).toBe(1)
    vi.advanceTimersByTime(1)
    expect(hits()).toBe(2)
    vi.advanceTimersByTime(29999)
    expect(hits()).toBe(2)
    vi.advanceTimersByTime(1)
    expect(hits()).toBe(3)
    expect(draw).toHaveBeenCalledTimes(3)
  } finally {
    draw.mockRestore()
    view.unmount()
    vi.useRealTimers()
  }
})
