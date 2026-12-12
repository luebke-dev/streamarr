vi.mock('boot/axios', () => ({
  api: { get: async () => ({ data: { next_episode: { guid: 'second' } } }) },
}))
vi.mock('vue-i18n', () => ({ useI18n: () => ({ t: (key) => key }) }))
import { mount, flushPromises } from '@vue/test-utils'
import { it, expect, vi } from 'vitest'
import { ref } from 'vue'
import GameStreamView from 'src/components/GameStreamView.vue'

const leave = vi.hoisted(() => vi.fn())
const mode = vi.hoisted(() => vi.fn().mockResolvedValue(true))
const stop = vi.hoisted(() => vi.fn().mockResolvedValue(null))
vi.mock('src/stores/auth', () => ({
  useAuthStore: () => ({ fetchGamingPreferences: async () => ({ keyboard_layout: 'de' }) }),
}))
vi.mock('src/services/mediaComponentsService', () => ({
  getContinueWatching: vi.fn(),
  saveViewingHistory: vi.fn(),
}))
vi.mock('src/composables/usePlay', () => ({}))
vi.mock('vue-router', () => ({ onBeforeRouteLeave: leave }))
vi.mock('src/utils/desktopPlatform', () => ({ isAndroidApp: () => true }))
vi.mock('src/utils/gamePreferences', async (original) => ({
  ...(await original()),
  hasTouchGameControls: () => true,
}))
vi.mock('src/services/nativePlayerCapacitor', () => ({
  setAndroidGameMode: mode,
  createCapacitorAdapter: () => ({ platform: 'android' }),
}))
vi.mock('src/services/lightraysService', () => ({
  stopGameSession: stop,
  renewGameTicket: vi.fn(),
}))
vi.mock('src/composables/useLightraysStreaming', () => ({
  useLightraysStreaming: () => ({
    streaming: ref(true),
    status: ref('streaming'),
    controllerConnected: ref(false),
    connectWebSocket: vi.fn(),
    stopStream: vi.fn(),
    bindInput: vi.fn(),
  }),
}))

it('enters Android game mode and lets Back reveal the toolbar before leaving', async () => {
  const view = mount(GameStreamView, {
    props: { sessionId: 'session' },
    global: {
      mocks: { $t: (key) => key },
      stubs: { QBtn: true, QTooltip: true, QSpace: true, QIcon: true, QSpinnerDots: true },
    },
  })
  await flushPromises()
  expect(mode).toHaveBeenCalledWith(true)
  const container = view.get('.game-stream-wrapper.handheld .stream-container')
  expect(container.get('.stream-video').element.nextElementSibling).toBe(
    container.get('.touch-pad').element,
  )
  const back = leave.mock.calls[0][0]
  expect(back()).toBe(false)
  await flushPromises()
  expect(view.find('.stream-toolbar').classes()).toContain('visible')
  expect(stop).not.toHaveBeenCalled()
  expect(back()).toBeUndefined()
  view.unmount()
  expect(mode).toHaveBeenLastCalledWith(false)
  expect(stop).toHaveBeenCalledExactlyOnceWith('session')
})

it('keeps the game visible when an Android overlay starts playback', async () => {
  const { useNativePlayback } = await import('src/composables/useNativePlayback')
  const { effectScope } = await import('vue')
  const scope = effectScope()
  document.body.classList.add('streamarr-native-video')
  try {
    const player = scope.run(() => useNativePlayback())
    player.state.value.active = true
    await flushPromises()
    expect(document.body.classList.contains('streamarr-native-video')).toBe(true)
    player.state.value.active = false
    await flushPromises()
    expect(document.body.classList.contains('streamarr-native-video')).toBe(true)
  } finally {
    scope.stop()
    document.body.classList.remove('streamarr-native-video')
  }
})
