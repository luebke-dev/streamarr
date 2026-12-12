import { mount, flushPromises } from '@vue/test-utils'
import { it, expect, vi } from 'vitest'
import GameStreamView from 'src/components/GameStreamView.vue'

const bridge = vi.hoisted(() => ({
  invoke: vi.fn(async () => {}),
  listen: vi.fn(async () => bridge.off),
  off: vi.fn(),
}))
vi.mock('@tauri-apps/api/core', () => ({ invoke: bridge.invoke }))
vi.mock('@tauri-apps/api/event', () => ({ listen: bridge.listen }))
vi.mock('vue-router', () => ({ onBeforeRouteLeave: vi.fn() }))
vi.mock('src/services/lightraysService', () => ({ renewGameTicket: vi.fn() }))
vi.mock('src/stores/auth', () => ({ useAuthStore: () => ({}) }))
vi.mock('boot/axios', () => ({ api: {} }))
vi.mock('src/components/GameVideo.vue', () => ({
  default: { template: '<div />', methods: { action: vi.fn() } },
}))

it('routes virtual controls and layout through the existing desktop game session', async () => {
  localStorage.clear()
  const view = mount(GameStreamView, {
    props: {
      sessionId: 'native',
      gameId: 'rdr',
      gameTitle: 'Red Dead Redemption',
      desktopState: { running: true, phase: 'streaming', width: 5120, height: 1440 },
    },
    global: {
      mocks: { $t: (key) => key },
      stubs: { QIcon: true, QTooltip: true },
    },
  })
  await flushPromises()
  expect(view.find('.stream-video').exists()).toBe(false)
  expect(view.find('.desktop-panel').exists()).toBe(true)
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
  await view.get('.disconnect').trigger('click')
  expect(view.emitted('disconnected')).toHaveLength(1)
  view.unmount()
  expect(bridge.off).toHaveBeenCalledTimes(2)
  localStorage.clear()
})
