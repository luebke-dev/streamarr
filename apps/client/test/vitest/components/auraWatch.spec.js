import { mount } from '@vue/test-utils'
import { it, expect, vi } from 'vitest'
import TouchActions from 'src/components/TouchActions.vue'
import { auraSource, auraDecision } from 'src/composables/useAuraWatch'

it('requires five consecutive misses and positive reacquisition before retry', () => {
  const next = auraDecision()
  for (const v of [false, false, false, false, null, false, false, false, false])
    expect(next(v)).toBe(false)
  expect(next(false)).toBe(true)
  for (let i = 0; i < 50; i++) expect(next(false)).toBe(false)
  expect(next(true)).toBe(false)
  for (let i = 0; i < 4; i++) expect(next(false)).toBe(false)
  expect(next(false)).toBe(true)
})

it('asks once per wheel, keeps the triggers down and stops after an unsuccessful cast', async () => {
  vi.useFakeTimers()
  localStorage.clear()
  const check = vi.fn(async () => false)
  const items = [12, 14].map((n) => ({
    code: 'Pad' + n,
    mods: ['Pad6', 'Pad7'],
    aura: Array(144).fill(10),
  }))
  const view = mount(TouchActions, {
    props: { positions: { 'action-a': { items } } },
    global: {
      mocks: { $t: (k) => k },
      provide: { [auraSource]: { scope: () => ['u', 'game', 0], check } },
    },
  })
  try {
    const b = view.get('.custom-action')
    b.element.setPointerCapture = vi.fn()
    Object.defineProperty(b.element, 'offsetParent', {
      value: { getBoundingClientRect: () => ({ width: 800, height: 400, left: 0, top: 0 }) },
    })
    const choose = async (y, x = 400) => {
      await b.trigger('pointerdown', { pointerId: 1, clientX: 400, clientY: 200 })
      await b.trigger('pointerup', { pointerId: 1, clientX: x, clientY: y })
    }
    await choose(110)
    expect(check).not.toHaveBeenCalled()
    await view.findAll('.aura-prompt button')[1].trigger('click')
    await vi.advanceTimersByTimeAsync(6000)
    expect(view.emitted('pad')).toEqual([
      [6, true],
      [7, true],
      [12, true],
      [12, false],
      [7, false],
      [6, false],
    ])
    expect(b.attributes('data-aura')).toBe('paused')
    await choose(200, 310)
    expect(view.find('.aura-prompt').exists()).toBe(false)
    await vi.advanceTimersByTimeAsync(1100)
    expect(view.emitted('pad').slice(-6)).toEqual([
      [6, true],
      [7, true],
      [14, true],
      [14, false],
      [7, false],
      [6, false],
    ])
    await choose(200)
    expect(b.attributes('data-aura')).toBeUndefined()
    check.mockResolvedValue(null)
    await choose(110)
    await vi.advanceTimersByTimeAsync(6000)
    expect(view.emitted('pad')).toHaveLength(12)
    expect(b.attributes('data-aura')).toBe('paused')
    await view.setProps({ blocked: true })
    expect(b.attributes('data-aura')).toBeUndefined()
  } finally {
    view.unmount()
    vi.useRealTimers()
    localStorage.clear()
  }
})

it.each([true, false])(
  'shares the profile GCD across RT, seal and blessing, external blessing=%s',
  async (external) => {
    vi.useFakeTimers()
    localStorage.clear()
    let present = false
    const events = []
    const start = performance.now()
    const binding = (code, mod, extra) => ({ code: 'Pad' + code, mods: ['Pad' + mod], ...extra })
    const positions = {
      'action-rt': {
        script: true,
        gapSeconds: 1,
        items: [binding(3, 7, { repeatSeconds: 10 }), binding(1, 7, { repeatSeconds: 10 })],
      },
      'action-seal': { items: [binding(0, 6, { repeatSeconds: 30 }), { code: 'Pad2' }] },
      'action-buff': {
        items: [binding(12, 6, { aura: Array(144).fill(10), priority: 1 }), { code: 'Pad2' }],
      },
      'action-manual': { items: [{ code: 'Pad4' }] },
    }
    const view = mount(TouchActions, {
      props: {
        positions,
        gcdSeconds: 1.5,
        onPad: (index, down) => {
          if (down && ![6, 7].includes(index)) events.push([index, performance.now() - start])
        },
      },
      global: {
        mocks: { $t: (k) => k },
        provide: { [auraSource]: { scope: () => ['u', 'game', 0], check: async () => present } },
      },
    })
    try {
      const tap = async (id) => {
        const b = view.get('[data-move="action-' + id + '"]')
        b.element.setPointerCapture = vi.fn()
        Object.defineProperty(b.element, 'offsetParent', {
          configurable: true,
          value: { getBoundingClientRect: () => ({ width: 800, height: 400, left: 0, top: 0 }) },
        })
        await b.trigger('pointerdown', { pointerId: 1, clientX: 400, clientY: 200 })
        await b.trigger('pointerup', { pointerId: 1, clientX: 400, clientY: 110 })
      }
      await tap('rt')
      await tap('seal')
      await tap('buff')
      await view.findAll('.aura-prompt button')[1].trigger('click')
      await vi.advanceTimersByTimeAsync(900)
      await tap('manual')
      present = external
      expect(events).toEqual([
        [3, 60],
        [4, 900],
      ])
      await vi.advanceTimersByTimeAsync(5100)
      expect(events.slice(2)).toEqual(
        external
          ? [
              [1, 1560],
              [0, 3060],
            ]
          : [
              [12, 1560],
              [1, 3060],
              [0, 4560],
            ],
      )
      await vi.advanceTimersByTimeAsync(60000)
      const auto = events.filter(([key]) => key !== 4)
      for (let i = 1; i < auto.length; i++)
        expect(auto[i][1] - auto[i - 1][1]).toBeGreaterThanOrEqual(1500)
      expect(auto.filter(([key]) => key === 12)).toHaveLength(external ? 0 : 1)
      await view.setProps({ blocked: true })
      const count = events.length
      await vi.advanceTimersByTimeAsync(90000)
      expect(events).toHaveLength(count)
      expect(vi.getTimerCount()).toBe(0)
    } finally {
      view.unmount()
      vi.useRealTimers()
      localStorage.clear()
    }
  },
)
