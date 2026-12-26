// Shared DOM navigation with native SDL or browser input.
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'

const invoke = vi.fn()

vi.mock('@tauri-apps/api/core', () => ({ invoke: (...args) => invoke(...args) }))

let desktop = true
vi.mock('src/platform/runtime', () => ({
  isDesktopApp: () => desktop,
}))

// The composable is imported per test so each gets a fresh module-level cache.
async function freshModule() {
  vi.resetModules()
  return import('src/shared/navigation/useCouchMode')
}

function grid() {
  document.body.innerHTML =
    '<div data-tv-shell><button data-couch-item="a"></button><button data-couch-item="b"></button><button data-couch-item="c"></button></div>'
  document.querySelectorAll('button').forEach((el, i) => {
    el.getBoundingClientRect = () => ({ left: i * 120, top: i * 120, width: 100, height: 100 })
  })
}

// Every mounted component, so each test can be torn down.
//
// Not mere tidiness: the composable registers a `document`-level `keydown`
// listener and removes it in `onBeforeUnmount`. A test that never unmounts
// leaves that listener alive, and a later test then sees a *previous* instance
// react to its event — which showed up as "an arrow key was swallowed while
// couch mode is off". The production code cleans up; the harness has to let it.
const mounted = []

// A minimal mount helper: the composable's lifecycle hooks need a component.
async function mountComposable(useFn) {
  const { defineComponent, h } = await import('vue')
  const { mount } = await import('@vue/test-utils')
  let api = null
  const Comp = defineComponent({
    setup() {
      api = useFn()
      return () => h('div')
    },
  })
  const wrapper = mount(Comp)
  mounted.push(wrapper)
  // Let the initial shell state and controller list settle.
  await new Promise((resolve) => setTimeout(resolve, 0))
  return { api, wrapper }
}

describe('useCouchMode', () => {
  beforeEach(() => {
    invoke.mockReset()
    desktop = true
    // The state the shell reports on mount, and a sane default for everything
    // else, so a test only has to override what it is about.
    // `args` is the second element, so the mock can answer honestly about what
    // it was asked for. A mock that always replies `active: true` makes
    // `setActive(false)` look broken when it is not.
    invoke.mockImplementation(async (command, args) => {
      if (command === 'couch_state') return { focus: null, active: false, pads: 0 }
      if (command === 'couch_pads') return []
      if (command === 'set_couch_mode') {
        return { focus: 'a', active: Boolean(args?.active), pads: 0 }
      }
      return undefined
    })
  })

  afterEach(() => {
    // Unmount first, so the composable's own cleanup runs — that is what removes
    // the document listener.
    while (mounted.length > 0) mounted.pop().unmount()
    // And clear the DOM: `discover()` reads it, so markup left by one test would
    // otherwise appear in the next one's layout.
    if (typeof document !== 'undefined') document.body.innerHTML = ''
    vi.useRealTimers()
    vi.restoreAllMocks()
    vi.unstubAllGlobals()
  })

  it.each([
    [412, 915, false],
    [915, 412, false],
    [1024, 768, true],
  ])('selects touch navigation for %dx%d screens', async (width, height, supported) => {
    desktop = false
    vi.stubGlobal('screen', { width, height })
    vi.stubGlobal('navigator', { maxTouchPoints: 5, getGamepads: () => [] })
    try {
      const { useCouchMode } = await freshModule()
      const { api } = await mountComposable(useCouchMode)
      expect(api.isSupported.value).toBe(supported)
    } finally {
      vi.unstubAllGlobals()
    }
  })

  it('uses SDL even if the desktop cannot restore the last size', async () => {
    invoke.mockRejectedValueOnce(new Error('unavailable'))
    const { useCouchMode } = await freshModule()
    const { api } = await mountComposable(useCouchMode)
    expect(invoke).toHaveBeenCalledWith('couch_state')
    expect(invoke).toHaveBeenCalledWith('couch_pads')
    expect(api.active.value).toBe(false)
    expect(api.isSupported.value).toBe(true)
  })

  it('supports browser navigation without calling the Tauri bridge', async () => {
    desktop = false
    const { useCouchMode } = await freshModule()
    const { api } = await mountComposable(useCouchMode)
    expect(invoke).not.toHaveBeenCalled()
    expect(api.isSupported.value).toBe(true)
  })

  it('restores a browser tile after back and ignores navigation during gameplay', async () => {
    desktop = false
    document.body.innerHTML =
      '<button data-couch-item="one">A</button><button data-couch-item="two">B</button>'
    const buttons = [...document.querySelectorAll('button')]
    buttons.forEach((el, i) => {
      el.getBoundingClientRect = () => ({ left: i * 120, top: 0, width: 100, height: 70 })
    })
    const { useCouchMode } = await freshModule()
    const { api } = await mountComposable(useCouchMode)
    const { api: game } = await mountComposable(useCouchMode)
    api.onRoute('/')
    await api.setActive(true)
    await api.move('right')
    expect(document.activeElement).toBe(buttons[1])
    api.onRoute('/media/a')
    await api.reportLayout()
    api.onRoute('/')
    await api.reportLayout()
    expect(document.activeElement).toBe(buttons[1])
    const clicked = vi.fn()
    buttons[1].addEventListener('click', clicked)
    await api.activate()
    buttons[1].setAttribute('data-tv-game', '')
    await api.activate()
    buttons[1].removeAttribute('data-tv-game')
    game.setSuppressed(true)
    await api.activate()
    expect(clicked).toHaveBeenCalledTimes(1)
    expect(document.querySelector('[data-tv-focus]')).toBeNull()
    expect(invoke).not.toHaveBeenCalled()
  })

  it('restores a title in the correct deferred row even when its occurrence number changes', async () => {
    desktop = false
    const { useCouchMode, controllerReturnTarget } = await freshModule()
    const { api } = await mountComposable(useCouchMode)
    const row = (key, top) => {
      const el = document.createElement('div')
      el.dataset.tvRow = key
      const card = document.createElement('button')
      card.dataset.couchItem = 'same-title'
      card.getBoundingClientRect = () => ({ top, left: 0, width: 100, height: 80 })
      el.appendChild(card)
      document.body.appendChild(el)
      return card
    }
    row('hero', 0)
    const middle = row('recent', 100)
    const last = row('lists/games', 200)
    api.onRoute('/')
    await api.move('down')
    await api.move('down')
    expect(document.activeElement).toBe(last)
    api.onRoute('/media/a')
    middle.parentElement.remove()
    last.parentElement.remove()
    api.onRoute('/')
    await api.reportLayout()
    expect(controllerReturnTarget()).toMatchObject({ row: 'lists/games', item: 'same-title' })
    const restored = row('lists/games', 200)
    await api.reportLayout()
    expect(document.activeElement).toBe(restored)
    expect(controllerReturnTarget()).toBeUndefined()
  })

  it('asks the shell for the pad count instead of assuming one', async () => {
    invoke.mockImplementation(async (command) => {
      if (command === 'couch_state') return { focus: 'x', active: true, pads: 0 }
      if (command === 'couch_pads') return [{ id: 0, name: 'Pad', layout: 'Standard' }]
      return undefined
    })
    const { useCouchMode } = await freshModule()
    const { api } = await mountComposable(useCouchMode)
    // The shell's reader is the authority: a machine with no controller must be
    // able to say so rather than leaving the user pressing buttons.
    expect(api.pads.value).toBe(1)
  })

  it('discovers focusable elements from the DOM, so the layout is never empty', async () => {
    document.body.innerHTML = `
      <div data-couch-item="a"></div>
      <div data-couch-item="b" data-couch-decorative="true"></div>
      <div></div>
    `
    // Give them geometry, or they are skipped as invisible. `isConnected` is
    // read-only on a real element and is already true for one in the document.
    for (const el of document.querySelectorAll('[data-couch-item]')) {
      el.getBoundingClientRect = () => ({ left: 0, top: 0, width: 100, height: 100 })
    }

    const { useCouchMode } = await freshModule()
    const { api } = await mountComposable(useCouchMode)
    const items = await api.reportLayout()
    expect(items.length).toBe(2)
    expect(items.map((i) => i.id).sort()).toEqual(['a', 'b'])
    expect(items.find((i) => i.id === 'b').decorative).toBe(true)
    document.body.innerHTML = ''
  })

  it('forgets an element that left the DOM', async () => {
    // Otherwise the focus moves to something no longer on screen.
    document.body.innerHTML = '<div data-couch-item="x"></div>'
    const el = document.querySelector('[data-couch-item]')
    el.getBoundingClientRect = () => ({ left: 0, top: 0, width: 10, height: 10 })

    const { useCouchMode } = await freshModule()
    const { api } = await mountComposable(useCouchMode)
    expect((await api.reportLayout()).length).toBe(1)

    document.body.innerHTML = ''
    expect((await api.reportLayout()).length).toBe(0)
    document.body.innerHTML = ''
  })

  it('measures DOM rectangles for navigation', async () => {
    const { useCouchMode } = await freshModule()
    const { api } = await mountComposable(useCouchMode)

    const element = {
      isConnected: true,
      getBoundingClientRect: () => ({ left: 10, top: 20, width: 200, height: 300 }),
      dataset: {},
      scrollIntoView: vi.fn(),
      click: vi.fn(),
    }
    api.registerElement('a', element)
    const items = await api.reportLayout()
    expect(items).toHaveLength(1)
    expect(items[0]).toMatchObject({ id: 'a', x: 10, y: 20, width: 200, height: 300 })
  })

  it('marks a decorative tile as such instead of dropping it', async () => {
    const { useCouchMode } = await freshModule()
    const { api } = await mountComposable(useCouchMode)

    const element = {
      isConnected: true,
      getBoundingClientRect: () => ({ left: 0, top: 0, width: 100, height: 50 }),
      dataset: { couchDecorative: 'true' },
      scrollIntoView: vi.fn(),
      click: vi.fn(),
    }
    api.registerElement('header', element)
    const items = await api.reportLayout()
    // Present for the geometry — otherwise the focus jumps across the gap it
    // leaves — but marked so the UI will not focus it.
    expect(items[0].decorative).toBe(true)
  })

  it('uses DOM geometry for multiple steps without sending the layout to Rust', async () => {
    grid()
    const { useCouchMode } = await freshModule()
    const { api } = await mountComposable(useCouchMode)
    invoke.mockClear()
    await api.move('right', 2)
    expect(api.focusId.value).toBe('c')
    expect(invoke).not.toHaveBeenCalled()
  })

  it('applies a focus effect by scrolling the element into view', async () => {
    invoke.mockImplementation(async (command) => {
      if (command === 'couch_state') return { focus: null, active: false, pads: 0 }
      if (command === 'couch_pads') return []
      return undefined
    })
    const { useCouchMode } = await freshModule()
    const { api } = await mountComposable(useCouchMode)
    const element = {
      isConnected: true,
      getBoundingClientRect: () => ({ left: 0, top: 0, width: 10, height: 10 }),
      dataset: {},
      scrollIntoView: vi.fn(),
      click: vi.fn(),
    }
    api.registerElement('b', element)
    await api.move('down')

    expect(api.focusId.value).toBe('b')
    expect(element.scrollIntoView).toHaveBeenCalled()
  })

  it('applies an activate effect by clicking the element', async () => {
    invoke.mockImplementation(async (command) => {
      if (command === 'couch_state') return { focus: null, active: false, pads: 0 }
      if (command === 'couch_pads') return []
      return undefined
    })
    const { useCouchMode } = await freshModule()
    const { api } = await mountComposable(useCouchMode)
    const element = {
      isConnected: true,
      getBoundingClientRect: () => ({ left: 0, top: 0, width: 10, height: 10 }),
      dataset: {},
      scrollIntoView: vi.fn(),
      click: vi.fn(),
    }
    api.registerElement('c', element)
    await api.activate()

    // The UI performs it: only it knows how "open" is expressed in a view.
    expect(element.click).toHaveBeenCalled()
  })

  it('moves and activates at normal size without triggering the sofa setting', async () => {
    grid()
    const clicked = vi.fn()
    document.querySelector('[data-couch-item="b"]').addEventListener('click', clicked)
    const { useCouchMode } = await freshModule()
    const { api } = await mountComposable(useCouchMode)
    expect(api.focusId.value).toBeNull()
    await api.move('right')
    await api.activate()
    expect(clicked).toHaveBeenCalledOnce()
    expect(api.active.value).toBe(false)
    expect(api.navigating.value).toBe(true)
    expect(document.body.classList.contains('tv-mode')).toBe(false)
    expect(invoke).not.toHaveBeenCalledWith('set_couch_mode', expect.anything())
  })

  it('navigates with arrow keys in either size, without capturing text editing', async () => {
    grid()
    const { useCouchMode } = await freshModule()
    const { api } = await mountComposable(useCouchMode)
    const right = (target) =>
      target.dispatchEvent(
        new KeyboardEvent('keydown', { key: 'ArrowRight', bubbles: true, cancelable: true }),
      )
    expect(right(document.body)).toBe(false)
    await vi.waitFor(() => expect(api.focusId.value).toBe('b'))
    expect(api.active.value).toBe(false)
    await api.setActive(true)
    expect(right(document.activeElement)).toBe(false)
    await vi.waitFor(() => expect(api.focusId.value).toBe('c'))
    const input = document.body.appendChild(document.createElement('input'))
    input.dispatchEvent(new Event('pointerdown', { bubbles: true }))
    input.focus()
    expect(right(input)).toBe(true)
    expect(api.navigating.value).toBe(false)
    expect(document.querySelector('[data-tv-focus]')).toBeNull()
    expect(api.active.value).toBe(true)
  })

  it('releases focus on Escape without changing the user-selected size', async () => {
    grid()
    const { useCouchMode } = await freshModule()
    const { api } = await mountComposable(useCouchMode)
    await api.setActive(true)
    await api.move('right')
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', cancelable: true }))
    await vi.waitFor(() => expect(api.navigating.value).toBe(false))
    expect(api.active.value).toBe(true)
    expect(api.focusId.value).toBeNull()
    expect(document.body.classList.contains('tv-mode')).toBe(true)
  })

  it('shares one state between two components that both use it', async () => {
    // Couch mode is one global mode, not per-component state. With a per-call
    // `ref` the toolbar button and a list would each have their own `active`
    // flag, their own focus, and their own pad poll timer draining the same
    // device queue — and two pollers fight over the repeat clock, so a held
    // direction moves twice as fast.
    const { useCouchMode } = await freshModule()
    const first = await mountComposable(useCouchMode)
    const second = await mountComposable(useCouchMode)

    first.api.active.value = true
    expect(second.api.active.value).toBe(true)

    await second.api.setActive(false)
    expect(first.api.active.value).toBe(false)
  })

  it('installs its listeners once, however many components use it', async () => {
    const { useCouchMode } = await freshModule()
    await mountComposable(useCouchMode)
    await mountComposable(useCouchMode)
    // One `couch_state` call, not two: the second mount must not reload the
    // shell or re-register the pad listener.
    const stateCalls = invoke.mock.calls.filter(([c]) => c === 'couch_state')
    expect(stateCalls).toHaveLength(1)
  })

  it('keeps the mode alive while another component still uses it', async () => {
    const { useCouchMode } = await freshModule()
    const first = await mountComposable(useCouchMode)
    const second = await mountComposable(useCouchMode)
    await first.api.setActive(true)

    // One component going away must not stop the pad reader for the other.
    first.wrapper.unmount()
    const index = mounted.indexOf(first.wrapper)
    if (index >= 0) mounted.splice(index, 1)
    expect(first.api.active.value).toBe(true)
    void second
  })

  it('only resizes the interface when toggled, preserving focus and window state', async () => {
    grid()
    const { useCouchMode } = await freshModule()
    const { api } = await mountComposable(useCouchMode)
    invoke.mockClear()
    await api.toggle()
    expect(document.body.classList.contains('tv-mode')).toBe(true)
    expect(api.navigating.value).toBe(false)
    await api.move('right')
    await api.toggle()
    expect(document.body.classList.contains('tv-mode')).toBe(false)
    expect(api.focusId.value).toBe('b')
    expect(invoke.mock.calls).toEqual([
      ['set_couch_mode', { active: true }],
      ['set_couch_mode', { active: false }],
    ])
  })

  it('keeps the pad active on a phone even without the size toggle', async () => {
    desktop = false
    grid()
    vi.spyOn(document, 'hasFocus').mockReturnValue(true)
    vi.stubGlobal('screen', { width: 393, height: 852 })
    const pad = { index: 0, mapping: 'standard', axes: [0, 0], buttons: [] }
    vi.stubGlobal('navigator', { maxTouchPoints: 5, getGamepads: () => [pad] })
    const { useCouchMode } = await freshModule()
    const { api } = await mountComposable(useCouchMode)
    expect(api.isSupported.value).toBe(false)
    pad.buttons[15] = true
    await vi.waitFor(() => expect(api.focusId.value).toBe('b'))
    expect(document.body.classList.contains('tv-mode')).toBe(false)
    expect(invoke).not.toHaveBeenCalled()
  })

  it('uses only SDL on desktop and clears held inputs on disconnect', async () => {
    const browser = vi.fn(() => [])
    vi.stubGlobal('navigator', { getGamepads: browser })
    grid()
    let connected = true
    invoke.mockImplementation(async (command) => {
      if (command === 'couch_state') return { focus: null, active: false }
      if (command === 'set_couch_mode') return { active: true }
      if (command === 'couch_pads')
        return connected ? [{ index: 0, mapping: 'standard', buttons: [], axes: [0, 1] }] : []
    })
    const { useCouchMode } = await freshModule()
    const { api } = await mountComposable(useCouchMode)
    vi.spyOn(document, 'hasFocus').mockReturnValue(true)
    await vi.waitFor(() => expect(api.focusId.value).toBe('b'))

    expect(api.focusId.value).toBe('b')
    expect(browser).not.toHaveBeenCalled()
    connected = false
    await vi.waitFor(() => expect(api.pads.value).toBe(0))
    connected = true
    await vi.waitFor(() => expect(api.focusId.value).toBe('c'))
    expect(api.pads.value).toBe(1)
    expect(api.active.value).toBe(false)
  })
})
