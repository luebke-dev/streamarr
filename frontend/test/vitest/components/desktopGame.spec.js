vi.mock('vue-i18n', () => ({ useI18n: () => ({ t: (key) => key }) }))
import { mount, flushPromises } from '@vue/test-utils'
import { it, expect, vi } from 'vitest'
import GameStreamView from 'src/components/GameStreamView.vue'
import { localGameSession } from 'src/services/gameSessions'

const bridge = vi.hoisted(() => ({
  invoke: vi.fn(async () => {}),
  listen: vi.fn(async () => bridge.off),
  off: vi.fn(),
  auth: { fetchGamingPreferences: async () => ({}), updateGamingPreferences: vi.fn() },
  restore: vi.fn(),
  get: vi.fn(),
  post: vi.fn(async () => ({ data: {} })),
}))
vi.mock('@tauri-apps/api/core', () => ({ invoke: bridge.invoke }))
vi.mock('@tauri-apps/api/event', () => ({ listen: bridge.listen }))
vi.mock('vue-router', () => ({ onBeforeRouteLeave: vi.fn() }))
vi.mock('src/services/lightraysService', () => ({
  renewGameTicket: vi.fn(),
  twitchAccount: async () => ({ configured: false }),
}))
vi.mock('src/stores/auth', () => ({ useAuthStore: () => bridge.auth }))
vi.mock('boot/axios', () => ({ api: { get: bridge.get, post: bridge.post } }))
vi.mock('src/components/GameVideo.vue', () => ({
  default: {
    name: 'GameVideo',
    template: '<div />',
    methods: { action: vi.fn(), restore: bridge.restore },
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
    layout: { x: 0.98, y: 0.06, size: 100 },
  })
  const [, event] = bridge.listen.mock.calls.find(([name]) => name === 'game:picture')
  event({ payload: { x: 0.3, y: 0.8, size: 135 } })
  await flushPromises()
  expect(bridge.invoke).toHaveBeenCalledWith('game_overlay', {
    layout: { x: 0.3, y: 0.8, size: 135 },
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

it('keeps desktop controls over the native underlay and maps mouse input to the video', async () => {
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
    window.dispatchEvent(new Event('blur'))
    await flushPromises()
    expect(captured()).toBe(false)
    window.dispatchEvent(new Event('focus'))
    keyEvent('keydown', 'w', 'KeyW')
    window.dispatchEvent(
      new KeyboardEvent('keydown', { ctrlKey: true, key: 'm', code: 'KeyM', cancelable: true }),
    )
    await flushPromises()
    expect(captured()).toBe(false)
    expect(keyboard().at(-1)).toMatchObject({ code: 'KeyW', pressed: false })
    const count = clicks().length
    await view.get('.stream-toolbar').trigger('mousedown', { button: 0 })
    expect(clicks()).toHaveLength(count)
    expect(view.get('.stream-toolbar').classes()).toContain('visible')
    window.dispatchEvent(
      new KeyboardEvent('keydown', { ctrlKey: true, altKey: true, shiftKey: true, code: 'KeyH' }),
    )
    await flushPromises()
    expect(captured()).toBe(true)
    expect(view.get('.stream-toolbar').classes()).not.toContain('visible')
  } finally {
    view.unmount()
  }
  expect(localGameSession.value).toBe('')
  expect(document.body.classList.contains('streamarr-native-video')).toBe(false)
})
