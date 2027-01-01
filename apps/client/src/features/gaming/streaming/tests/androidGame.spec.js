vi.mock('src/shared/api/client', () => ({
  api: {
    get: async (path) => ({
      data:
        path === '/api/art/rdr'
          ? new Blob(['poster'], { type: 'image/jpeg' })
          : { next_episode: { guid: 'second' } },
    }),
  },
}))
vi.mock('vue-i18n', () => ({ useI18n: () => ({ t: (key) => key }) }))
import { mount, flushPromises } from '@vue/test-utils'
import { it, expect, vi } from 'vitest'
import { ref } from 'vue'
import { localGameSession } from 'src/features/gaming/sessions/gameSessions'
import GameStreamView from 'src/features/gaming/streaming/GameStreamView.vue'

const publishContext = vi.hoisted(() => vi.fn(async () => 3599))
const account = vi.hoisted(() => ({ user: null }))
const leave = vi.hoisted(() => vi.fn())
const networkInfo = vi.hoisted(() => vi.fn(async () => ({})))
const watchNetwork = vi.hoisted(() => vi.fn())
const handoff = vi.hoisted(() => vi.fn())
const mode = vi.hoisted(() => vi.fn().mockResolvedValue(true))
const stop = vi.hoisted(() => vi.fn().mockResolvedValue(null))
vi.mock('src/shared/session/auth', () => ({
  useAuthStore: () => ({
    ...account,
    fetchGamingPreferences: async () => ({ keyboard_layout: 'de' }),
  }),
}))
vi.mock('src/features/playback/progress/historyApi', () => ({
  getContinueWatching: vi.fn(),
  saveViewingHistory: vi.fn(),
}))
vi.mock('src/features/playback/usePlay', () => ({}))
vi.mock('vue-router', () => ({ onBeforeRouteLeave: leave }))
const platform = vi.hoisted(() => ({ android: true }))
vi.mock('src/platform/runtime', () => ({
  isDesktopApp: () => false,
  isAndroidApp: () => platform.android,
  isIosApp: () => false,
}))
vi.mock('src/features/gaming/sessions/gamePreferences', async (original) => ({
  ...(await original()),
  hasTouchGameControls: () => true,
}))
vi.mock('src/platform/android/game', () => ({
  setAndroidGameMode: mode,
  androidGameLens: vi.fn(),
  androidGameNetwork: networkInfo,
  listenGameNetwork: watchNetwork,
  androidGameCodecs: async () => ['av1', 'h264'],
  requestControllerBattery: vi.fn(),
}))
vi.mock('src/features/gaming/sessions/coordinatorService', () => ({
  twitchAccount: vi.fn(async () => ({ configured: false })),
  twitchChannel: vi.fn(),
  twitchCommand: vi.fn(),
  stopGameSession: stop,
  gameGpuPercent: vi.fn(async () => 98),
  renewGameTicket: vi.fn(),
}))
const endOwnGame = vi.hoisted(() => vi.fn().mockResolvedValue({}))
const keepGameActive = vi.hoisted(() => vi.fn(() => true))
vi.mock('src/features/gaming/sessions/gameSessions', () => ({
  localGameSession: { value: '' },
  companionForSession: async () => null,
  endOwnGame,
  publishGameContext: publishContext,
}))
let onDetached, onPadMenu, connected, live, phase, sampleStats, quality
vi.mock('src/features/gaming/streaming/useCoordinatorStreaming', () => ({
  useCoordinatorStreaming: (options) => {
    quality = options.quality
    onDetached = options.onDetached
    onPadMenu = options.onPadMenu
    connected = ref(false)
    sampleStats = ref({ fps: 59.9, mbps: '12.7', rtt: 12, phone: 97, charging: true, battery: 0 })
    live = ref(true)
    phase = ref('streaming')
    return {
      keepGameActive,
      handoff,
      applyQuality: vi.fn(),
      releaseInputs: vi.fn(),
      suspendGamepad: vi.fn(),
      resumeGamepad: vi.fn(),
      streaming: live,
      status: phase,
      stats: sampleStats,
      controllerConnected: connected,
      capturePad: vi.fn(),
      connectWebSocket: vi.fn(),
      stopStream: vi.fn(),
      bindInput: vi.fn(),
    }
  },
}))

it('shows warnings only in the open Android toolbar and yields to reconnection', async () => {
  const view = mount(GameStreamView, {
    props: { sessionId: 'session' },
    global: { mocks: { $t: (key) => key } },
  })
  await flushPromises()
  sampleStats.value = { fps: 30, loss: 12 }
  await flushPromises()
  expect(view.find('.stream-toolbar.visible').exists()).toBe(false)
  expect(view.find('.stream-warning').exists()).toBe(false)
  const video = view.getComponent({ name: 'GameVideo' })
  video.vm.$emit('toggle-toolbar')
  await flushPromises()
  expect(
    view.get('.stream-toolbar.visible .media-dock + .twitch-dock + .stream-warning').text(),
  ).toContain('playPage.streamLoss')
  video.vm.$emit('toggle-toolbar')
  await flushPromises()
  expect(view.find('.stream-warning').exists()).toBe(false)
  phase.value = 'reconnecting'
  await flushPromises()
  expect(view.find('.stream-warning').exists()).toBe(false)
  expect(view.get('.connection-notice').exists()).toBe(true)
  view.unmount()
})

it('uses server utilization only when the FPS collapse persists', async () => {
  const view = mount(GameStreamView, {
    props: { sessionId: 'session' },
    global: { mocks: { $t: (key) => key } },
  })
  for (const fps of [60, 60, 20, 20]) {
    sampleStats.value = { fps }
    await flushPromises()
  }
  view.getComponent({ name: 'GameVideo' }).vm.$emit('toggle-toolbar')
  await flushPromises()
  expect(view.get('.stream-warning').text()).toContain('playPage.streamGpu')
  view.unmount()
})

it('honours the existing warnings preference', async () => {
  localStorage.setItem('streamarr.desktop.game.v1', JSON.stringify({ warnings: false }))
  const view = mount(GameStreamView, {
    props: { sessionId: 'session' },
    global: { mocks: { $t: (key) => key } },
  })
  view.getComponent({ name: 'GameVideo' }).vm.$emit('toggle-toolbar')
  sampleStats.value = { fps: 30, loss: 12 }
  await flushPromises()
  expect(view.get('.stream-toolbar.visible').exists()).toBe(true)
  expect(view.find('.stream-warning').exists()).toBe(false)
  view.unmount()
  localStorage.removeItem('streamarr.desktop.game.v1')
})

it('asks on Android Back and closes only the stream after a server acknowledgement', async () => {
  const view = mount(GameStreamView, {
    props: { sessionId: 'session' },
    global: {
      mocks: { $t: (key) => key },
      stubs: { QBtn: true, QTooltip: true, QSpace: true, QIcon: true, QSpinnerDots: true },
    },
  })
  await flushPromises()
  expect(mode).toHaveBeenCalledWith(true, 1)
  const container = view.get('.game-stream-wrapper.handheld .stream-container')
  expect(container.get('.stream-video').element.nextElementSibling).toBe(
    container.get('.touch-pad').element,
  )
  const back = leave.mock.calls.at(-1)[0]
  expect(back()).toBe(false)
  await flushPromises()
  expect(view.find('.exit-card').exists()).toBe(true)
  expect(back()).toBe(false)
  await flushPromises()
  expect(view.find('.exit-card').exists()).toBe(false)
  await view.get('.disconnect').trigger('click')
  await view.get('.keep-game').trigger('click')
  expect(keepGameActive).toHaveBeenCalledOnce()
  expect(view.emitted('disconnected')).toBeUndefined()
  onDetached()
  expect(view.emitted('disconnected')).toHaveLength(1)
  expect(back()).toBeUndefined()
  view.unmount()
  expect(mode).toHaveBeenLastCalledWith(false)
  expect(stop).not.toHaveBeenCalled()
  expect(endOwnGame).not.toHaveBeenCalled()
})

it('asks before ending a joined session and lets the user retry a failed stop', async () => {
  const view = mount(GameStreamView, {
    props: { sessionId: 'joined', attached: true },
    global: { mocks: { $t: (key) => key } },
  })
  await flushPromises()
  await view.get('.disconnect').trigger('click')
  await view.get('.cancel-exit').trigger('click')
  expect(endOwnGame).not.toHaveBeenCalled()
  await view.get('.disconnect').trigger('click')
  endOwnGame.mockRejectedValueOnce(new Error('offline'))
  await view.get('.end-game').trigger('click')
  await flushPromises()
  expect(view.find('[role=alert]').exists()).toBe(true)
  expect(view.emitted('disconnected')).toBeUndefined()
  await view.get('.end-game').trigger('click')
  await flushPromises()
  expect(endOwnGame).toHaveBeenLastCalledWith('joined')
  onDetached()
  expect(view.emitted('disconnected')).toHaveLength(1)
  view.unmount()
  expect(stop).not.toHaveBeenCalled()
})

it('keeps the game visible when an Android overlay starts playback', async () => {
  const { useNativePlayback } = await import('src/features/playback/native/useNativePlayback')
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

it('toggles the toolbar only for short taps on uncovered game video', async () => {
  const view = mount(GameStreamView, {
    props: { sessionId: 'session' },
    global: {
      mocks: { $t: (key) => key },
      stubs: { QBtn: true, QTooltip: true, QSpace: true, QIcon: true, QSpinnerDots: true },
    },
  })
  await flushPromises()
  const video = view.get('.stream-video')
  const visible = () => view.get('.stream-toolbar').classes().includes('visible')
  expect(view.find('.toolbar-handle').exists()).toBe(false)
  expect(view.find('.toolbar-row .game-title').exists()).toBe(false)
  await view.setProps({
    gameTitle: 'Red Dead Redemption',
    gameMedia: { poster_path: '/api/art/rdr' },
  })
  await flushPromises()
  expect(view.get('.game-poster').attributes('src')).toMatch(/^blob:/)
  expect(view.find('.batteries [aria-label="playPage.phoneCharging"]').exists()).toBe(true)
  expect(view.get('.toolbar-row .game-title').text()).toBe('Red Dead Redemption')
  expect(view.findAll('.volume-handle')).toHaveLength(1)
  expect(view.get('.batteries').text()).toBe('97%')
  expect(view.get('.stream-toolbar .fps').text()).toBe('60 FPS')
  expect(view.get('.stream-status .bitrate [name="mdi-download-network-outline"]').exists()).toBe(
    true,
  )
  expect(view.get('.stream-status .bitrate strong').text()).toBe('12.7')
  expect(view.get('.stream-status .bitrate').text()).toContain('Mbit/s')
  await view.get('.batteries').trigger('click')
  expect(view.find('.debug-overlay').exists()).toBe(true)
  await view.get('.session-clock').trigger('click')
  expect(view.find('.debug-overlay').exists()).toBe(false)
  expect(view.get('.stream-toolbar .quality:not(.batteries):not(.session-clock)').text()).toContain(
    '12 ms',
  )
  const volume = view.get('.stream-toolbar .volume-handle')
  expect(view.find('[data-move="volume"]').exists()).toBe(false)
  const finger = {
    pointerId: 4,
    pointerType: 'touch',
    isPrimary: true,
    button: 0,
    clientX: 70,
    clientY: 80,
  }
  await video.trigger('pointerdown', finger)
  await video.trigger('pointermove', { ...finger, clientX: 120 })
  await video.trigger('pointerup', finger)
  expect(visible()).toBe(false)
  await video.trigger('pointerdown', finger)
  await video.trigger('pointercancel', finger)
  await video.trigger('pointerup', finger)
  expect(visible()).toBe(false)
  await video.trigger('pointerdown', finger)
  await video.trigger('pointerup', finger)
  expect(visible()).toBe(true)
  await volume.trigger('click')
  expect(view.find('.audio-mixer').exists()).toBe(true)
  await view.get('.mixer-layer').trigger('pointerdown')
  expect(view.find('.audio-mixer').exists()).toBe(false)
  for (const control of [
    view.get('.touch-pad'),
    view.get('.volume-handle'),
    view.get('.stream-toolbar'),
  ]) {
    await control.trigger('pointerdown', finger)
    await control.trigger('pointerup', finger)
  }
  expect(visible()).toBe(true)
  await video.trigger('pointerdown', finger)
  await video.trigger('pointerup', finger)
  expect(visible()).toBe(false)
  view.unmount()
})

it('swaps touch controls for Xbox controls and keeps the toolbar accessible', async () => {
  const view = mount(GameStreamView, {
    props: { sessionId: 'session' },
    global: {
      mocks: { $t: (key) => key },
      stubs: { QBtn: false, QTooltip: true, QSpace: true, QIcon: true, QSpinnerDots: true },
    },
  })
  await flushPromises()
  expect(view.find('.touch-pad.edge-controls').exists()).toBe(true)
  const rect = vi
    .spyOn(HTMLElement.prototype, 'getBoundingClientRect')
    .mockImplementation(function () {
      return { width: 40, height: 36, top: 0, left: [...documentOrder()].indexOf(this) * 44 }
    })
  const documentOrder = () => view.element.querySelectorAll('.toolbar-row button')
  connected.value = true
  onPadMenu('guide')
  await flushPromises()
  expect(view.find('.touch-pad').exists()).toBe(false)
  expect(view.get('.batteries [aria-label="playPage.controllerBattery"]').text()).toBe('0%')
  expect(view.get('[data-tv-focus]').attributes('aria-label')).toBe('playPage.gameVideo')
  onPadMenu('right')
  await flushPromises()
  expect(view.get('[data-tv-focus]').classes()).toContain('volume-handle')
  onPadMenu('activate')
  await flushPromises()
  expect(view.find('.audio-mixer').exists()).toBe(true)
  onPadMenu('back')
  await flushPromises()
  expect(view.get('[data-tv-focus]').classes()).toContain('volume-handle')
  rect.mockRestore()
  onPadMenu('back')
  await flushPromises()
  expect(view.find('[data-tv-focus]').exists()).toBe(false)
  connected.value = false
  await flushPromises()
  expect(view.find('.touch-pad.edge-controls').exists()).toBe(true)
  view.unmount()
})

it('counts from the server session time even while the toolbar is hidden', async () => {
  vi.useFakeTimers({ toFake: ['performance', 'setInterval', 'clearInterval'] })
  account.user = { guid: 'owner' }
  const view = mount(GameStreamView, {
    props: { sessionId: 'live', gameTitle: 'Red Dead Redemption' },
    global: {
      mocks: { $t: (key) => key },
      stubs: { QBtn: true, QTooltip: true, QSpace: true, QIcon: true, QSpinnerDots: true },
    },
  })
  try {
    await flushPromises()
    expect(view.get('.session-clock + .quality .fps').exists()).toBe(true)
    expect(view.get('.session-clock time').text()).toMatch(/^\d{2}:\d{2}$/)
    expect(view.get('.session-time').text()).toBe('0:59:59')
    vi.advanceTimersByTime(2000)
    onPadMenu('guide')
    await flushPromises()
    expect(view.get('.session-time').text()).toBe('1:00:01')
    await vi.advanceTimersByTimeAsync(1000)
    expect(view.get('.session-time').text()).toBe('1:00:02')
  } finally {
    view.unmount()
    account.user = null
    vi.useRealTimers()
  }
})

it('reports a companion playback change immediately without waiting for the heartbeat', async () => {
  account.user = { guid: 'player' }
  const view = mount(GameStreamView, {
    props: { sessionId: 'live' },
    global: { mocks: { $t: (key) => key } },
  })
  try {
    await flushPromises()
    publishContext.mockClear()
    view.getComponent({ name: 'GameVideo' }).vm.$emit('companion')
    await flushPromises()
    expect(publishContext).toHaveBeenCalledOnce()
    expect(publishContext.mock.lastCall[0]).toBe('live')
  } finally {
    view.unmount()
    account.user = null
  }
})

it('persists rumble strength and energy settings directly from the streaming toolbar', async () => {
  const key = 'streamarr.desktop.game.v1'
  localStorage.setItem(key, JSON.stringify({ rumble: true, energySaver: false }))
  const view = mount(GameStreamView, {
    props: { sessionId: 'active' },
    global: { mocks: { $t: (key) => key } },
  })
  try {
    connected.value = true
    await flushPromises()
    onPadMenu('guide')
    await flushPromises()
    await view.get('[aria-label="playPage.gameOptions"]').trigger('click')
    const options = view.get('.quick-quality')
    await options.get('input[max="100"]').setValue('65')
    expect(JSON.parse(localStorage.getItem(key)).rumbleStrength).toBe(65)
    const toggle = options
      .findAll('.q-toggle')
      .find((item) => item.text().includes('playPage.energySaver'))
    await toggle.trigger('click')
    expect(JSON.parse(localStorage.getItem(key)).energySaver).toBe(true)
    await options.get('input[max="240"]').setValue('75')
    expect(JSON.parse(localStorage.getItem(key)).playMinutes).toBe(75)
  } finally {
    view.unmount()
    localStorage.removeItem(key)
  }
})

it('limits the layout bar to editing tools and lets users preview and undo a new action', async () => {
  const view = mount(GameStreamView, {
    props: { sessionId: 'session' },
    global: {
      mocks: { $t: (key) => key },
      stubs: { QTooltip: true, QIcon: true, QSpinnerDots: true },
    },
  })
  await flushPromises()
  onPadMenu('guide')
  await flushPromises()
  await view.get('[aria-label="playPage.gameOptions"]').trigger('click')
  await view.get('.pad-options .full-width').trigger('click')
  const bar = view.get('.layout-tools')
  expect(bar.findAll('button').map((button) => button.attributes('aria-label'))).toEqual([
    'playPage.layoutPreview',
    'playPage.addAction',
    'playPage.addWheel',
    'playPage.layoutGrid',
    'playPage.layoutUndo',
    'playPage.layoutReset',
    'playPage.cancel',
    'playPage.layoutSave',
  ])
  expect(view.find('.touch-pad').exists()).toBe(true)
  await bar.get('[aria-label="playPage.addAction"]').trigger('click')
  await view.get('.action-editor input').setValue('Pet')
  await view.get('.action-editor').trigger('submit')
  expect(view.get('.custom-action').text()).toBe('Pet')
  await bar.get('[aria-label="playPage.layoutPreview"]').trigger('click')
  expect(view.find('.editing').exists()).toBe(false)
  await bar.get('[aria-label="playPage.layoutPreview"]').trigger('click')
  await bar.get('[aria-label="playPage.layoutUndo"]').trigger('click')
  expect(view.find('.custom-action').exists()).toBe(false)
  await bar.get('[aria-label="playPage.cancel"]').trigger('click')
  expect(view.find('.layout-tools').exists()).toBe(false)
  view.unmount()
})

it('keeps the same media player and shows controls across a game outage', async () => {
  const view = mount(GameStreamView, {
    props: { sessionId: 'game' },
    global: {
      mocks: { $t: (key) => key },
      stubs: { QIcon: true, QTooltip: true, QSpinnerDots: true },
    },
  })
  await flushPromises()
  const media = view.getComponent({ name: 'GameVideo' }).vm.$.uid
  live.value = false
  phase.value = 'reconnecting'
  await flushPromises()
  expect(view.find('.game-preparation').exists()).toBe(false)
  expect(view.get('.stream-toolbar').classes()).toContain('visible')
  expect(view.get('.connection-notice').text()).toContain('playPage.gameReconnecting')
  expect(view.get('.fps').text()).toBe('0 FPS')
  expect(view.get('.bitrate strong').text()).toBe('—')
  expect(view.find('.touch-pad').exists()).toBe(false)
  phase.value = 'interrupted'
  await flushPromises()
  expect(view.get('.connection-notice').text()).toContain('playPage.retry')
  expect(view.getComponent({ name: 'GameVideo' }).vm.$.uid).toBe(media)
  live.value = true
  phase.value = 'streaming'
  await flushPromises()
  expect(view.find('.connection-notice').exists()).toBe(false)
  expect(view.getComponent({ name: 'GameVideo' }).vm.$.uid).toBe(media)
  view.unmount()
})

it('locks surface and PiP taps until unlocked, but still shows connection loss', async () => {
  const view = mount(GameStreamView, {
    props: { sessionId: 'game' },
    global: {
      mocks: { $t: (key) => key },
      stubs: { QIcon: true, QTooltip: true, QSpinnerDots: true },
    },
  })
  await flushPromises()
  const video = view.get('.stream-video')
  const tap = async () => {
    const finger = {
      pointerId: 1,
      pointerType: 'touch',
      button: 0,
      isPrimary: true,
      clientX: 240,
      clientY: 120,
    }
    await video.trigger('pointerdown', finger)
    await video.trigger('pointerup', finger)
  }
  const visible = () => view.get('.stream-toolbar').classes().includes('visible')
  await tap()
  expect(visible()).toBe(true)
  await view.get('.toolbar-lock').trigger('click')
  expect(view.getComponent({ name: 'GameVideo' }).props('locked')).toBe(true)
  expect(visible()).toBe(false)
  await tap()
  expect(visible()).toBe(false)
  view.getComponent({ name: 'GameVideo' }).vm.$emit('toggle-toolbar')
  await flushPromises()
  expect(visible()).toBe(false)
  phase.value = 'reconnecting'
  await flushPromises()
  expect(visible()).toBe(true)
  phase.value = 'streaming'
  await flushPromises()
  expect(visible()).toBe(false)
  await view.get('.unlock-toolbar').trigger('click')
  expect(view.getComponent({ name: 'GameVideo' }).props('locked')).toBe(false)
  expect(visible()).toBe(true)
  await tap()
  expect(visible()).toBe(false)
  view.unmount()
})

it('asks before leaving in a browser and waits for the host to acknowledge the detach', async () => {
  platform.android = false
  const view = mount(GameStreamView, {
    props: { sessionId: 'web' },
    global: {
      mocks: { $t: (key) => key },
      stubs: { QIcon: true, QTooltip: true, QSpinnerDots: true, GameVideo: true },
    },
  })
  try {
    await flushPromises()
    expect(localGameSession.value).toBe('web')
    expect(leave.mock.calls.at(-1)[0]()).toBe(false)
    await flushPromises()
    await view.get('.cancel-exit').trigger('click')
    expect(view.find('.exit-card').exists()).toBe(false)
    await view.get('.disconnect').trigger('click')
    keepGameActive.mockClear()
    await view.get('.keep-game').trigger('click')
    await flushPromises()
    expect(keepGameActive).toHaveBeenCalledOnce()
    expect(view.emitted('disconnected')).toBeUndefined()
    onDetached()
    expect(view.emitted('disconnected')).toHaveLength(1)
  } finally {
    view.unmount()
    platform.android = true
  }
  expect(localGameSession.value).toBe('')
})

it('asks before cancelling a browser launch and tracks changes to the local session', async () => {
  platform.android = false
  const view = mount(GameStreamView, {
    props: { sessionId: 'pending' },
    global: { mocks: { $t: (key) => key }, stubs: { QBtn: true, QSpinnerDots: true } },
  })
  try {
    await flushPromises()
    live.value = false
    phase.value = 'pending'
    await view.setProps({ sessionId: 'new-id' })
    expect(localGameSession.value).toBe('new-id')
    await view.get('.game-preparation .back').trigger('click')
    expect(view.find('.exit-card').exists()).toBe(true)
    expect(view.emitted('back')).toBeUndefined()
    await view.get('.cancel-exit').trigger('click')
    phase.value = 'error'
    await flushPromises()
    expect(localGameSession.value).toBe('')
  } finally {
    view.unmount()
    platform.android = true
  }
})

it('switches network limits in place and retains the WLAN settings', async () => {
  const connection = Object.assign(new EventTarget(), { type: 'wifi' })
  const original = Object.getOwnPropertyDescriptor(navigator, 'connection')
  Object.defineProperty(navigator, 'connection', { configurable: true, value: connection })
  const key = 'streamarr.desktop.game.v1'
  localStorage.setItem(
    key,
    JSON.stringify({
      bitrate: 58,
      networkProfiles: { cellular: { bitrate: 8, fps: 30, adaptive: false } },
    }),
  )
  const view = mount(GameStreamView, {
    props: { sessionId: 'live' },
    global: { mocks: { $t: (key) => key } },
  })
  try {
    await flushPromises()
    expect(quality.value).toMatchObject({ fps: 60, bitrate: 58, adaptive: true })
    connection.type = 'cellular'
    connection.dispatchEvent(new Event('change'))
    expect(quality.value).toMatchObject({ fps: 30, bitrate: 8, adaptive: false })
    connection.type = 'wifi'
    connection.dispatchEvent(new Event('change'))
    expect(quality.value).toMatchObject({ fps: 60, bitrate: 58, adaptive: true })
  } finally {
    view.unmount()
    if (original) Object.defineProperty(navigator, 'connection', original)
    else delete navigator.connection
    localStorage.removeItem(key)
  }
})

it('limits high FPS live without overwriting the Android network profiles', async () => {
  const key = 'streamarr.desktop.game.v1'
  const networkProfiles = {
    wifi: { fps: 120, bitrate: 58, adaptive: true },
    cellular: { fps: 60, bitrate: 12, adaptive: true },
  }
  localStorage.setItem(key, JSON.stringify({ networkProfiles }))
  const view = mount(GameStreamView, {
    props: { sessionId: 'live' },
    global: { mocks: { $t: (key) => key } },
  })
  try {
    await flushPromises()
    for (const [info, fps] of [
      [{ phone: 80 }, 120],
      [{ phone: 30 }, 90],
      [{ phone: 20 }, 60],
      [{ phone: 20, charging: true }, 120],
      [{ warm: true }, 90],
      [{ hot: true }, 60],
      [{ powerSave: true }, 60],
      [{ network: 'cellular' }, 60],
      [{ network: 'wifi' }, 120],
    ]) {
      sampleStats.value = { network: 'wifi', ...info }
      await flushPromises()
      expect(quality.value).toMatchObject({ fps, sourceFps: 120 })
    }
    expect(JSON.parse(localStorage.getItem(key)).networkProfiles).toEqual(networkProfiles)
  } finally {
    view.unmount()
    localStorage.removeItem(key)
  }
})

it('renews once per Android default network even between two Wi-Fi networks', async () => {
  vi.useFakeTimers()
  const stop = vi.fn()
  networkInfo.mockResolvedValue({ id: 'one', network: 'wifi' })
  watchNetwork.mockReturnValue(stop)
  const view = mount(GameStreamView, {
    props: { sessionId: 'live' },
    global: { mocks: { $t: (key) => key } },
  })
  try {
    await flushPromises()
    const [notify] = watchNetwork.mock.lastCall
    await vi.advanceTimersByTimeAsync(300)
    expect(handoff).not.toHaveBeenCalled()
    for (const [id, network] of [
      ['two', 'wifi'],
      ['three', 'cellular'],
      ['four', 'wifi'],
    ]) {
      networkInfo.mockResolvedValue({ id, network })
      notify()
      notify()
      await vi.advanceTimersByTimeAsync(300)
      expect(handoff).toHaveBeenLastCalledWith(network)
      notify()
      await vi.advanceTimersByTimeAsync(300)
    }
    expect(handoff).toHaveBeenCalledTimes(3)
  } finally {
    view.unmount()
    vi.useRealTimers()
    networkInfo.mockResolvedValue({})
  }
  expect(stop).toHaveBeenCalledOnce()
})

it('shows estimated play time by the phone and forces saving independently of the profile', async () => {
  const key = 'streamarr.desktop.game.v1'
  const saved = JSON.stringify({ fps: 120, bitrate: 45, adaptive: false, energySaver: false })
  localStorage.setItem(key, saved)
  const clock = vi.spyOn(performance, 'now').mockReturnValue(0)
  const view = mount(GameStreamView, {
    props: { sessionId: 'live' },
    global: { mocks: { $t: (key) => key } },
  })
  try {
    await flushPromises()
    const toggle = view.get('.toolbar-row .force-saving')
    expect(toggle.attributes('aria-pressed')).toBe('false')
    await toggle.trigger('click')
    expect(toggle.attributes('aria-pressed')).toBe('true')
    expect(quality.value).toMatchObject({ fps: 30, bitrate: 8, saving: true })
    expect(view.find('.battery-time').exists()).toBe(false)
    for (let second = 0; second <= 60; second += 5) {
      clock.mockReturnValue(second * 1000)
      sampleStats.value = { phone: 80, chargeUah: 2460000 - second * 400, charging: false }
      await flushPromises()
    }
    expect(view.get('.stream-status .batteries .battery-time').text()).toBe('≈ 1h 42m')
    connected.value = true
    sampleStats.value = { phone: 80, charging: true, battery: 44 }
    await flushPromises()
    expect(view.find('.battery-time').exists()).toBe(false)
    expect(view.get('.batteries').text()).toContain('44%')
    expect(toggle.attributes('aria-pressed')).toBe('false')
    expect(quality.value).toMatchObject({ fps: 120, bitrate: 45, saving: false })
    await toggle.trigger('click')
    sampleStats.value = { phone: 81, charging: true }
    await flushPromises()
    expect(quality.value.saving).toBe(true)
    await toggle.trigger('click')
    expect(quality.value).toMatchObject({ fps: 120, bitrate: 45, saving: false })
    expect(localStorage.getItem(key)).toBe(saved)
  } finally {
    view.unmount()
    clock.mockRestore()
    localStorage.removeItem(key)
  }
})

it('shows Twitch viewers including zero only in the main status area while live', async () => {
  const { twitchAccount, twitchChannel, twitchCommand } =
    await import('src/features/gaming/sessions/coordinatorService')
  twitchAccount.mockResolvedValueOnce({ configured: true, linked: true, login: 'example' })
  twitchCommand.mockResolvedValueOnce('live').mockResolvedValueOnce('off')
  twitchChannel.mockResolvedValueOnce({ viewers: 0 }).mockResolvedValueOnce({ viewers: 12 })
  const view = mount(GameStreamView, {
    props: { sessionId: 'session' },
    global: { mocks: { $t: (key) => key } },
  })
  try {
    await flushPromises()
    const video = view.getComponent({ name: 'GameVideo' })
    video.vm.$emit('toggle-toolbar')
    await flushPromises()
    const count = '.stream-toolbar.visible .stream-status .twitch-viewers'
    expect(view.get(count).text()).toBe('0')
    expect(view.get('.toolbar-row + .media-dock + .twitch-dock').isVisible()).toBe(true)
    expect(view.find('.twitch-dock .mdi-eye-outline').exists()).toBe(false)
    video.vm.$emit('toggle-toolbar')
    await flushPromises()
    video.vm.$emit('toggle-toolbar')
    await flushPromises()
    expect(view.get(count).text()).toBe('12')
    await view.get('.twitch-dock [aria-label="twitch.stop"]').trigger('click')
    await flushPromises()
    expect(view.find('.twitch-viewers').exists()).toBe(false)
  } finally {
    view.unmount()
  }
})

it.each([
  'accept',
  'skip',
  'back',
  'attached',
  'live',
  'yes',
  'no',
  'takeover',
  'launcher',
  'missing',
])('handles Twitch launch prompt %s', async (choice) => {
  const { twitchAccount, twitchCommand } =
    await import('src/features/gaming/sessions/coordinatorService')
  const { saveTwitchOptions, twitchOptions } =
    await import('src/features/gaming/sessions/gamePreferences')
  account.user = { guid: 'tester' }
  const auto = ['yes', 'attached', 'live', 'takeover', 'launcher', 'missing'].includes(choice)
  saveTwitchOptions(
    'tester',
    auto ? { startMode: 'yes' } : choice === 'no' ? { startMode: 'no' } : { askStart: true },
  )
  expect(twitchOptions('other').startMode).toBe('no')
  twitchAccount.mockResolvedValueOnce({ configured: true })
  twitchCommand
    .mockClear()
    .mockResolvedValueOnce(choice === 'live' ? 'live' : 'off')
    .mockResolvedValue('live')
  const view = mount(GameStreamView, {
    props: {
      sessionId: 'session',
      attached: choice === 'attached',
      takeover: choice === 'takeover',
      gameMedia:
        choice === 'missing'
          ? null
          : {
              title: 'Game',
              extra_data: choice === 'launcher' ? { launcher: 'steam' } : {},
            },
    },
    global: { mocks: { $t: (key) => key } },
  })
  try {
    await flushPromises()
    expect(twitchCommand.mock.calls.length).toBe(choice === 'yes' ? 2 : 1)
    if (choice === 'back') {
      expect(view.find('.go-live').exists()).toBe(true)
      leave.mock.calls.at(-1)[0]()
    }
    if (choice === 'skip') await view.get('.cancel-exit').trigger('click')
    if (choice === 'accept') await view.get('.go-live').trigger('click')
    await flushPromises()
    expect(view.find('.go-live').exists()).toBe(false)
    const starts = ['yes', 'accept'].includes(choice) ? [['session', 'start']] : []
    expect(twitchCommand.mock.calls.slice(1)).toEqual(starts)
    live.value = false
    await flushPromises()
    live.value = true
    await flushPromises()
    expect(view.find('.go-live').exists()).toBe(false)
    expect(twitchCommand.mock.calls.slice(1)).toEqual(starts)
  } finally {
    view.unmount()
    account.user = null
    localStorage.clear()
  }
})

it('saves Twitch chat and launch mode independently for the current player', async () => {
  const { twitchAccount } = await import('src/features/gaming/sessions/coordinatorService')
  const { twitchOptions } = await import('src/features/gaming/sessions/gamePreferences')
  const { default: TwitchSettings } = await import('src/features/account/gaming/TwitchSettings.vue')
  account.user = { guid: 'tester' }
  twitchAccount.mockResolvedValueOnce({ configured: true, linked: true, login: 'example' })
  const view = mount(TwitchSettings, {
    global: { stubs: { QExpansionItem: { template: '<div><slot /></div>' } } },
  })
  try {
    await flushPromises()
    await view.get('.q-btn-toggle button').trigger('click')
    expect(twitchOptions('tester')).toMatchObject({ startMode: 'yes', autoChat: false })
    await view.findAll('.q-toggle').at(-1).trigger('click')
    await view.findAll('.q-btn-toggle button').at(-1).trigger('click')
    expect(twitchOptions('tester')).toMatchObject({ startMode: 'ask', autoChat: true })
    expect(twitchOptions('other')).toMatchObject({ startMode: 'no', autoChat: false })
  } finally {
    view.unmount()
    account.user = null
    localStorage.clear()
  }
})

it.each(['ask', 'stop', 'keep', 'cancel', 'failed'])(
  'handles active Twitch on parking: %s',
  async (mode) => {
    const { twitchAccount, twitchCommand } =
      await import('src/features/gaming/sessions/coordinatorService')
    const { saveTwitchOptions, twitchOptions } =
      await import('src/features/gaming/sessions/gamePreferences')
    account.user = { guid: 'tester' }
    saveTwitchOptions('tester', { leaveMode: mode, gameMinutes: 12, twitchMinutes: 45 })
    expect(twitchOptions('tester')).not.toHaveProperty('twitchMinutes')
    expect(twitchOptions('tester')).not.toHaveProperty('gameMinutes')
    twitchAccount.mockResolvedValueOnce({ configured: true })
    twitchCommand
      .mockClear()
      .mockResolvedValueOnce('live')
      .mockResolvedValue(mode === 'failed' ? 'failed' : 'off')
    keepGameActive.mockClear()
    const view = mount(GameStreamView, {
      props: { sessionId: 'session' },
      global: { mocks: { $t: (key) => key } },
    })
    try {
      await flushPromises()
      await view.get('.disconnect').trigger('click')
      await view.get('.keep-game').trigger('click')
      if (!['stop', 'keep'].includes(mode)) {
        expect(keepGameActive).not.toHaveBeenCalled()
        await view
          .get(
            mode === 'cancel' ? '.cancel-exit' : mode === 'ask' ? '.keep-twitch' : '.stop-twitch',
          )
          .trigger('click')
      }
      await flushPromises()
      expect(twitchCommand.mock.calls.slice(1)).toEqual(
        ['stop', 'failed'].includes(mode) ? [['session', 'stop']] : [],
      )
      expect(keepGameActive).toHaveBeenCalledTimes(['cancel', 'failed'].includes(mode) ? 0 : 1)
      if (mode === 'failed') expect(view.get('[role="alert"]').text()).toBe('twitch.stopError')
    } finally {
      view.unmount()
      account.user = null
      localStorage.clear()
    }
  },
)

it('reserves stationary holds for floating and swipe controls unless the lens was explicitly armed', async () => {
  const { androidGameLens } = await import('src/platform/android/game')
  const key = 'streamarr.desktop.game.v1'
  localStorage.setItem(key, JSON.stringify({ leftControl: 'floating', rightControl: 'swipe' }))
  document.body.classList.add('streamarr-native-video')
  const view = mount(GameStreamView, {
    props: { sessionId: 'live' },
    global: { mocks: { $t: (key) => key } },
  })
  try {
    await flushPromises()
    vi.useFakeTimers()
    androidGameLens.mockClear()
    const video = view.get('.stream-video')
    const container = view.get('.stream-container').element
    container.setPointerCapture = vi.fn()
    container.getBoundingClientRect = () => ({ left: 0, width: 800 })
    const finger = {
      pointerId: 1,
      pointerType: 'touch',
      isPrimary: true,
      button: 0,
      clientX: 120,
      clientY: 100,
    }
    for (const x of [120, 600]) {
      await video.trigger('pointerdown', { ...finger, clientX: x })
      await vi.advanceTimersByTimeAsync(800)
      expect(androidGameLens).not.toHaveBeenCalled()
      if (x === 120) expect(view.get('.stick.left').element.style.visibility).toBe('visible')
      await video.trigger('pointercancel', { ...finger, clientX: x })
    }
    await video.trigger('pointerdown', finger)
    await video.trigger('pointerup', finger)
    const button = view.get('[aria-label="playPage.touchLens"]')
    await button.trigger('click')
    await video.trigger('pointerdown', finger)
    expect(androidGameLens).toHaveBeenCalledTimes(1)
    expect(view.get('.stick.left').element.style.visibility).toBe('hidden')
    await video.trigger('pointerup', finger)
    expect(androidGameLens).toHaveBeenLastCalledWith({})
    await video.trigger('pointerdown', finger)
    expect(view.get('.stick.left').element.style.visibility).toBe('visible')
  } finally {
    view.unmount()
    document.body.classList.remove('streamarr-native-video')
    localStorage.removeItem(key)
    vi.useRealTimers()
  }
})

it('guests have a local controller and leave without ending or parking someone else’s game', async () => {
  keepGameActive.mockClear()
  endOwnGame.mockClear()
  const view = mount(GameStreamView, {
    props: {
      sessionId: 'shared',
      partySession: 'shared',
      partyController: 3,
      partyGuest: true,
      attached: true,
    },
    global: {
      mocks: { $t: (key) => key },
      stubs: { QBadge: true, QTooltip: true, QIcon: true, PartyDetails: true },
    },
  })
  await flushPromises()
  expect(view.find('.touch-pad').exists()).toBe(true)
  expect(view.findComponent({ name: 'TwitchButton' }).exists()).toBe(false)
  expect(view.find('[aria-label="playPage.gameMatchResolution"]').exists()).toBe(false)
  expect(view.find('[aria-label="playPage.gameKeyboard"]').exists()).toBe(false)
  // Initial attach also refreshes the roster now that a spectator is connected.
  expect(view.emitted('party-reconnected')).toHaveLength(1)
  phase.value = 'reconnecting'
  await flushPromises()
  phase.value = 'streaming'
  await flushPromises()
  expect(view.emitted('party-reconnected')).toHaveLength(2)
  await view.get('.disconnect').trigger('click')
  expect(view.find('.end-game').exists()).toBe(false)
  await view.get('.keep-game').trigger('click')
  expect(view.emitted('disconnected')).toHaveLength(1)
  expect(keepGameActive).not.toHaveBeenCalled()
  expect(endOwnGame).not.toHaveBeenCalled()
  view.unmount()
})
