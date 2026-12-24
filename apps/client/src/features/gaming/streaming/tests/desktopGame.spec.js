const translate = vi.hoisted(() => vi.fn((key) => key))
vi.mock('vue-i18n', () => ({ useI18n: () => ({ t: translate }) }))
import { mount, flushPromises } from '@vue/test-utils'
import { it, expect, vi } from 'vitest'
import GameStreamView from 'src/features/gaming/streaming/GameStreamView.vue'
import { writePreferences } from 'src/features/gaming/sessions/gamePreferences'
import { localGameSession } from 'src/features/gaming/sessions/gameSessions'

const bridge = vi.hoisted(() => ({
  invoke: vi.fn(async () => {}),
  listen: vi.fn(async () => bridge.off),
  off: vi.fn(),
  auth: { fetchGamingPreferences: async () => ({}), updateGamingPreferences: vi.fn() },
  restore: vi.fn(),
  picture: vi.fn(),
  get: vi.fn(),
  post: vi.fn(async () => ({ data: {} })),
}))
vi.mock('@tauri-apps/api/core', () => ({ invoke: bridge.invoke, isTauri: () => true }))
vi.mock('@tauri-apps/api/event', () => ({ listen: bridge.listen }))
vi.mock('vue-router', () => ({ onBeforeRouteLeave: vi.fn() }))
vi.mock('src/features/gaming/sessions/coordinatorService', () => ({
  renewGameTicket: vi.fn(),
  twitchAccount: async () => ({ configured: false }),
}))
vi.mock('src/shared/session/auth', () => ({ useAuthStore: () => bridge.auth }))
vi.mock('src/shared/api/client', () => ({ api: { get: bridge.get, post: bridge.post } }))
vi.mock('src/features/gaming/overlays/GameVideo.vue', () => ({
  default: {
    name: 'GameVideo',
    template: '<div />',
    methods: { action: bridge.picture, restore: bridge.restore },
  },
}))

it('routes virtual controls and layout through the existing desktop game session', async () => {
  localStorage.clear()
  const view = mount(GameStreamView, {
    props: {
      sessionId: 'native',
      gameId: 'rdr',
      gameTitle: 'Red Dead Redemption',
      desktopState: {
        running: true,
        phase: 'streaming',
        stats: { embedded: false },
        width: 5120,
        height: 1440,
      },
    },
    global: {
      mocks: { $t: (key) => key },
      stubs: { QIcon: true, QTooltip: true },
    },
  })
  await flushPromises()
  expect(view.find('.stream-video').exists()).toBe(false)
  expect(view.find('.desktop-panel').exists()).toBe(false)
  expect(view.get('.stream-toolbar .resume-game').exists()).toBe(true)
  await view.get('[aria-label="playPage.gameOptions"]').trigger('click')
  const profiles = view.findAll('.profile-switch button')
  expect(profiles[0].attributes('aria-pressed')).toBe('true')
  await profiles[1].trigger('click')
  expect(profiles[1].attributes('aria-pressed')).toBe('true')
  expect(bridge.invoke).toHaveBeenCalledWith('game_overlay', {
    layout: { x: 0.98, y: 0.06, size: 100, opacity: 1, split: false },
  })
  const [, event] = bridge.listen.mock.calls.find(([name]) => name === 'game:picture')
  event({ payload: { x: 0.3, y: 0.8, size: 135 } })
  await flushPromises()
  expect(bridge.invoke).toHaveBeenCalledWith('game_overlay', {
    layout: { x: 0.3, y: 0.8, size: 135, opacity: 1, split: false },
  })
  view.getComponent({ name: 'GameVideo' }).vm.$emit('video-opacity', 0.4)
  expect(bridge.invoke).toHaveBeenCalledWith('game_overlay', {
    layout: { x: 0.3, y: 0.8, size: 135, opacity: 0.4, split: false },
  })
  view.getComponent({ name: 'TouchGamepad' }).vm.$emit('input', {
    buttons: Array(16).fill(false),
    triggers: [0, 225],
    sticks: [0, 0, 0.8, 0],
  })
  expect(bridge.invoke).toHaveBeenCalledWith('game_input', {
    message: { type: 'gamepadtrigger', index: 1, value: 225 },
  })
  expect(bridge.invoke).toHaveBeenCalledWith('game_input', {
    message: { type: 'gamepadaxis', stick: 1, axis: 0, value: 0.8 },
  })
  await view.get('[aria-label="playPage.gameFullscreen"]').trigger('click')
  expect(view.emitted('fullscreen')).toHaveLength(1)
  const [, menu] = bridge.listen.mock.calls.find(([name]) => name === 'game:pad-menu')
  menu({ payload: 'guide' })
  await flushPromises()
  expect(view.get('.stream-toolbar').classes()).toContain('visible')
  menu({ payload: 'guide' })
  await flushPromises()
  expect(bridge.invoke).toHaveBeenCalledWith('game_resume_input')
  menu({ payload: 'exit' })
  await flushPromises()
  expect(view.get('.exit-card').exists()).toBe(true)
  await view.get('.cancel-exit').trigger('click')
  expect(bridge.invoke.mock.calls.filter(([cmd]) => cmd === 'game_resume_input')).toHaveLength(2)
  expect(bridge.invoke.mock.calls.filter(([cmd]) => cmd === 'game_hud').at(-1)[1].hud.prompt).toBe(
    false,
  )
  await view.get('.disconnect').trigger('click')
  expect(view.emitted('disconnected')).toBeUndefined()
  await view.get('.keep-game').trigger('click')
  await flushPromises()
  expect(bridge.invoke).toHaveBeenCalledWith('game_keep_active')
  expect(view.emitted('disconnected')).toBeUndefined()
  expect(bridge.invoke).not.toHaveBeenCalledWith('game_stop')
  view.unmount()
  expect(bridge.off).toHaveBeenCalledTimes(2)
  localStorage.clear()
})

it('restores a playing episode on the first desktop frame and keeps PiP through a reconnect', async () => {
  bridge.auth.user = { guid: 'owner' }
  bridge.get.mockResolvedValueOnce({
    data: [
      {
        session_id: 'live',
        context: {
          media_age_seconds: 4.25,
          media: {
            kind: 'episode',
            guid: 'episode',
            position: 90.5,
            paused: false,
            video_volume: 23,
          },
        },
      },
    ],
  })
  const state = (phase) => ({ running: true, phase, width: 5120, height: 1440 })
  const view = mount(GameStreamView, {
    props: {
      sessionId: 'live',
      gameId: 'game',
      attached: true,
      takeover: true,
      desktopState: state('connecting'),
    },
    global: { mocks: { $t: (key) => key }, stubs: { QIcon: true, QTooltip: true } },
  })
  try {
    await flushPromises()
    expect(bridge.restore).not.toHaveBeenCalled()
    await view.setProps({ desktopState: state('streaming') })
    await flushPromises()
    expect(bridge.restore).toHaveBeenCalledWith(
      expect.objectContaining({ guid: 'episode', position: 94.75, video_volume: 23 }),
    )
    const instance = view.getComponent({ name: 'GameVideo' }).vm.$.uid
    for (const phase of ['connecting', 'negotiating', 'streaming']) {
      await view.setProps({ desktopState: state(phase) })
      await flushPromises()
      expect(
        bridge.invoke.mock.calls.filter(([cmd]) => cmd === 'game_hud').at(-1)?.[1].hud.reconnecting,
      ).toBe(phase !== 'streaming')
      expect(view.getComponent({ name: 'GameVideo' }).vm.$.uid).toBe(instance)
    }
    expect(bridge.restore).toHaveBeenCalledTimes(1)
    expect(bridge.get).toHaveBeenCalledTimes(1)
    await view.setProps({
      desktopState: { ...state('streaming'), stats: { resolution: [1920, 1080] } },
    })
    await flushPromises()
    expect(bridge.invoke).toHaveBeenCalledWith('game_quality', {
      bitrate: 20000,
      fps: 60,
      scale: 100,
      framePacing: 'balanced',
    })
  } finally {
    view.unmount()
    delete bridge.auth.user
  }
})

it('switches controller mouse mode from the toolbar only for the current session', async () => {
  localStorage.setItem('streamarr.desktop.game.v1', JSON.stringify({ padMouse: true }))
  const desktopState = (connected) => ({
    running: true,
    phase: 'streaming',
    stats: { embedded: true, controller_connected: connected },
  })
  const view = mount(GameStreamView, {
    props: { sessionId: 'native', gameId: 'wow', desktopState: desktopState(true) },
    global: { mocks: { $t: (key) => key }, stubs: { QIcon: true, QTooltip: true } },
  })
  try {
    await flushPromises()
    const toggle = '[aria-label="playPage.inputpadMouse"]'
    const active = () =>
      bridge.invoke.mock.calls.filter(([cmd]) => cmd === 'game_hud').at(-1)[1].hud.inputProfile.padMouse
    expect(active()).toBe(false)
    await view.get(toggle).trigger('click')
    await flushPromises()
    expect(active()).toBe(true)
    expect(view.get(toggle).attributes('aria-pressed')).toBe('true')
    await view.setProps({ desktopState: desktopState(false) })
    await flushPromises()
    expect(view.find(toggle).exists()).toBe(false)
    expect(active()).toBe(false)
  } finally {
    view.unmount()
    localStorage.clear()
  }
})

it('keeps desktop controls over the native underlay and maps mouse input to the video', async () => {
  localStorage.setItem('streamarr.desktop.game.v1', JSON.stringify({ relative: false }))
  const view = mount(GameStreamView, {
    props: {
      sessionId: 'native',
      gameId: 'rdr',
      gameTitle: 'RDR2',
      desktopState: {
        running: true,
        phase: 'streaming',
        stats: null,
      },
    },
    global: { mocks: { $t: (key) => key }, stubs: { QIcon: true, QTooltip: true } },
  })
  try {
    await flushPromises()
    expect(localGameSession.value).toBe('native')
    expect(view.find('.desktop-panel').exists()).toBe(false)
    expect(view.find('.loading-container').exists()).toBe(true)
    expect(view.find('.resume-game').exists()).toBe(false)
    expect(view.find('video.stream-video').exists()).toBe(false)
    await view.setProps({
      desktopState: {
        running: true,
        phase: 'streaming',
        stats: { embedded: true, native_pointer: true, resolution: [5120, 1440] },
      },
    })
    await flushPromises()
    expect(view.find('.desktop-panel').exists()).toBe(false)
    expect(view.find('.resume-game').exists()).toBe(false)
    expect(view.find('.loading-container').exists()).toBe(false)
    expect(document.body.classList.contains('streamarr-native-video')).toBe(true)
    const surface = view.get('.stream-video')
    surface.element.getBoundingClientRect = () => ({ left: 0, top: 0, width: 1280, height: 720 })
    const keyEvent = (type, key, code, repeat = false) =>
      window.dispatchEvent(new KeyboardEvent(type, { key, code, repeat, cancelable: true }))
    const keyboard = () =>
      bridge.invoke.mock.calls
        .filter(([cmd, p]) => cmd === 'game_input' && p.message.type === 'key')
        .map(([, p]) => p.message)
    const start = keyboard().length
    for (const [k, code] of [
      ['w', 'KeyW'],
      ['a', 'Unidentified'],
      ['s', ''],
      ['d', 'KeyD'],
    ]) {
      keyEvent('keydown', k, code)
      keyEvent('keydown', k, code, true)
    }
    keyEvent('keyup', 'D', 'KeyD')
    window.dispatchEvent(new Event('blur'))
    window.dispatchEvent(new Event('focus'))
    expect(keyboard().slice(start)).toEqual([
      ...['KeyW', 'KeyA', 'KeyS', 'KeyD'].map((code) => ({ type: 'key', code, pressed: true })),
      ...['KeyD', 'KeyW', 'KeyA', 'KeyS'].map((code) => ({ type: 'key', code, pressed: false })),
    ])
    await surface.trigger('mousemove', { clientX: 640, clientY: 360 })
    expect(bridge.invoke).toHaveBeenCalledWith('game_input', {
      message: { type: 'mouseabs', x: 2560, y: 720, w: 5120, h: 1440 },
    })
    await surface.trigger('mousedown', { button: 0, clientX: 640, clientY: 360 })
    window.dispatchEvent(new MouseEvent('mouseup', { button: 0 }))
    const clicks = () =>
      bridge.invoke.mock.calls
        .filter(([cmd, payload]) => cmd === 'game_input' && payload.message.type === 'mousebutton')
        .map(([, payload]) => payload.message)
    expect(clicks().slice(-2)).toEqual(
      [true, false].map((pressed) => ({ type: 'mousebutton', button: 0, pressed })),
    )
    const captured = () =>
      bridge.invoke.mock.calls.filter(([cmd]) => cmd === 'game_hud').at(-1)[1].hud.captureMouse
    await flushPromises()
    expect(captured()).toBe(true)
    expect(surface.classes()).not.toContain('relative-capture')
    window.dispatchEvent(new Event('blur'))
    await flushPromises()
    expect(captured()).toBe(false)
    window.dispatchEvent(new Event('focus'))
    const toggle = (repeat = false) =>
      window.dispatchEvent(
        new KeyboardEvent('keydown', {
          ctrlKey: true,
          altKey: true,
          shiftKey: true,
          key: 'M',
          code: 'KeyM',
          cancelable: true,
          repeat,
        }),
      )
    window.dispatchEvent(
      new KeyboardEvent('keydown', { ctrlKey: true, key: 'm', code: 'KeyM', cancelable: true }),
    )
    keyEvent('keyup', 'm', 'KeyM')
    await flushPromises()
    expect(captured()).toBe(true)
    keyEvent('keydown', 'w', 'KeyW')
    expect(toggle()).toBe(false)
    toggle(true)
    await flushPromises()
    expect(captured()).toBe(false)
    expect(keyboard().at(-1)).toMatchObject({ code: 'KeyW', pressed: false })
    expect(surface.element.style.cursor).toBe('default')
    const mouseEvents = () =>
      bridge.invoke.mock.calls.filter(
        ([cmd, payload]) =>
          cmd === 'game_input' && ['mouseabs', 'mousemove', 'wheel'].includes(payload.message.type),
      )
    const initialMotion = mouseEvents().length
    await surface.trigger('mousemove', { clientX: 720, clientY: 400 })
    await surface.trigger('wheel', { deltaY: 15 })
    expect(mouseEvents()).toHaveLength(initialMotion)
    const count = clicks().length
    await view.get('.stream-toolbar').trigger('mousedown', { button: 0 })
    expect(clicks()).toHaveLength(count)
    expect(view.get('.stream-toolbar').classes()).toContain('visible')
    expect(toggle()).toBe(false)
    await flushPromises()
    expect(captured()).toBe(true)
    expect(surface.element.style.cursor).toBe('none')
    expect(view.get('.stream-toolbar').classes()).not.toContain('visible')
  } finally {
    view.unmount()
  }
  expect(localGameSession.value).toBe('')
  expect(document.body.classList.contains('streamarr-native-video')).toBe(false)
})

it('uses the active toolbar binding in the accessible label, native HUD and keyboard handler', async () => {
  localStorage.clear()
  writePreferences({ shortcuts: { controls: 'KeyP' } })
  bridge.invoke.mockClear()
  const view = mount(GameStreamView, {
    props: {
      sessionId: 'native',
      gameId: 'game',
      desktopState: { running: true, phase: 'streaming', stats: { embedded: true } },
    },
    global: { mocks: { $t: (key) => key }, stubs: { QIcon: true, QTooltip: true } },
  })
  try {
    await flushPromises()
    expect(view.get('[aria-label="playPage.gamePointerLock"]').attributes('aria-keyshortcuts'))
      .toBe('Control+Alt+Shift+P')
    const hud = () => bridge.invoke.mock.calls.filter(([cmd]) => cmd === 'game_hud').at(-1)[1].hud
    expect(hud().lines).toContain('playPage.nativeGame.hud')
    expect(translate).toHaveBeenCalledWith('playPage.nativeGame.hud', {
      controls: 'P', picker: 'M', mixer: 'A', broadcast: 'B',
    })
    const locked = hud().captureMouse
    window.dispatchEvent(new KeyboardEvent('keydown', {
      code: 'KeyP', ctrlKey: true, shiftKey: true, altKey: true,
    }))
    await flushPromises()
    expect(hud().captureMouse).toBe(!locked)
  } finally {
    view.unmount()
    localStorage.clear()
  }
})

it('leaves movement to native relative capture by default even at the window edge', async () => {
  localStorage.clear()
  bridge.invoke.mockClear()
  const view = mount(GameStreamView, {
    props: {
      sessionId: 'native',
      gameId: 'rdr',
      gameTitle: 'RDR2',
      desktopState: {
        running: true,
        phase: 'streaming',
        stats: { embedded: true, native_pointer: true, resolution: [5120, 1440] },
      },
    },
    global: { mocks: { $t: (key) => key }, stubs: { QIcon: true, QTooltip: true } },
  })
  try {
    await flushPromises()
    expect(
      bridge.invoke.mock.calls.filter(([cmd]) => cmd === 'game_hud').at(-1)[1].hud.captureMouse,
    ).toBe(true)
    const gameSurface = view.get('.desktop-input')
    view.getComponent({ name: 'GameVideo' }).vm.$emit('split', true)
    await flushPromises()
    expect(view.get('.stream-container').classes()).toContain('side-by-side')
    expect(gameSurface.classes()).toContain('relative-capture')
    for (const captured of [false, true]) {
      window.dispatchEvent(
        new KeyboardEvent('keydown', { code: 'KeyM', ctrlKey: true, shiftKey: true, altKey: true }),
      )
      await flushPromises()
      expect(gameSurface.classes().includes('relative-capture')).toBe(captured)
    }
    for (const [code, action] of Object.entries({
      Space: 'pause',
      PageUp: 'previous',
      PageDown: 'next',
      ArrowRight: 'forward',
      ArrowLeft: 'rewind',
      KeyU: 'mute',
      KeyV: 'size',
      KeyI: 'skip',
      Backspace: 'close',
    })) {
      const chord = { code, ctrlKey: true, shiftKey: true, altKey: true, cancelable: true }
      bridge.picture.mockClear()
      window.dispatchEvent(new KeyboardEvent('keydown', chord))
      window.dispatchEvent(new KeyboardEvent('keydown', { ...chord, repeat: true }))
      expect(bridge.picture).toHaveBeenCalledExactlyOnceWith(action)
      expect(
        bridge.invoke.mock.calls.some(
          ([cmd, p]) => cmd === 'game_input' && p.message.code === code,
        ),
      ).toBe(false)
    }
    window.dispatchEvent(new Event('blur'))
    await flushPromises()
    expect(
      bridge.invoke.mock.calls.filter(([cmd]) => cmd === 'game_hud').at(-1)[1].hud.captureMouse,
    ).toBe(false)
    window.dispatchEvent(new Event('focus'))
    await flushPromises()
    expect(
      bridge.invoke.mock.calls.filter(([cmd]) => cmd === 'game_hud').at(-1)[1].hud.captureMouse,
    ).toBe(true)
    const surface = view.get('.stream-video')
    surface.element.getBoundingClientRect = () => ({ left: 0, top: 0, width: 1280, height: 720 })
    await surface.trigger('mousemove', { clientX: 1279, clientY: 360 })
    expect(
      bridge.invoke.mock.calls.some(
        ([cmd, p]) => cmd === 'game_input' && p.message.type === 'mouseabs',
      ),
    ).toBe(false)
  } finally {
    view.unmount()
  }
})

it('moves audio to the other player and parks only the selected peer', async () => {
  vi.useFakeTimers()
  bridge.auth.user = { guid: 'owner' }
  let kick = false
  let here = false
  bridge.post.mockImplementation(async (url, body) => {
    if (!url.endsWith('sessions/context')) return { data: {} }
    const { id, action } = body.device
    if (action === 'listen') here = true
    const clients = { [id]: { kind: 'desktop', disconnect: kick }, phone: { kind: 'android' } }
    return { data: { devices: { clients, owner: here && !kick ? id : 'phone' } } }
  })
  bridge.get.mockResolvedValue({ data: [] })
  const view = mount(GameStreamView, {
    props: {
      sessionId: 'live',
      gameId: 'game',
      desktopState: { running: true, phase: 'streaming', width: 1920, height: 1080 },
    },
    global: { mocks: { $t: (key) => key }, stubs: { QIcon: true, QTooltip: true, QBadge: true } },
  })
  try {
    await flushPromises()
    expect(bridge.invoke).toHaveBeenCalledWith('game_volume', { gain: 0 })
    await view.get('[aria-label="playPage.gameDevices"]').trigger('click')
    expect(view.get('.exit-card').text()).toContain('Android')
    const listen = view.findAll('.exit-card button').find((b) => b.text().includes('listenHere'))
    await listen.trigger('click')
    await flushPromises()
    expect(bridge.invoke).toHaveBeenCalledWith('game_volume', { gain: 1 })
    await view.get('.cancel-exit').trigger('click')
    bridge.invoke.mockClear()
    kick = true
    await vi.advanceTimersByTimeAsync(2600)
    await flushPromises()
    expect(bridge.invoke).toHaveBeenCalledWith('game_keep_active')
    expect(bridge.invoke).not.toHaveBeenCalledWith('game_stop')
  } finally {
    view.unmount()
    delete bridge.auth.user
    vi.useRealTimers()
  }
})
