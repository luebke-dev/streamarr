vi.mock('boot/axios', () => ({
  api: { get: async () => ({ data: { next_episode: { guid: 'second' } } }) },
}))
vi.mock('vue-i18n', () => ({ useI18n: () => ({ t: (key) => key }) }))
import { mount, flushPromises } from '@vue/test-utils'
import { it, expect, vi } from 'vitest'
import { shallowRef } from 'vue'
import GameVideo from 'src/components/GameVideo.vue'

vi.mock('src/stores/auth', () => ({
  useAuthStore: () => ({ fetchPlaybackPreferences: async () => ({ skip_intro_mode: 'button' }) }),
}))
vi.mock('src/services/nativePlayer', () => ({
  getNativePlayer: () => ({ playbackExtras: mocks.playbackExtras }),
}))
const mocks = vi.hoisted(() => ({
  playbackExtras: vi.fn(async () => {}),
  startPlayback: vi.fn(),
  stopStreaming: vi.fn(async () => {}),
  getPlaylistUrl: () => 'playlist',
  getContinueWatching: vi.fn(),
  saveViewingHistory: vi.fn(async () => {}),
}))
const player = {
  state: shallowRef({}),
  subscribe: vi.fn(),
  open: vi.fn(),
  setPaused: vi.fn(),
  seek: vi.fn(),
  stop: vi.fn(),
}
vi.mock('src/composables/useNativePlayback', () => ({
  useNativePlayback: (options) => Object.assign(player, options),
}))
vi.mock('src/composables/usePlay', () => mocks)
vi.mock('src/services/mediaComponentsService', () => mocks)

it('resumes an episode and releases only the video session on close', async () => {
  mocks.getContinueWatching.mockResolvedValue([
    { episode_guid: 'ep', progress_seconds: 91, show_title: 'Series' },
  ])
  mocks.startPlayback.mockResolvedValue({
    session_id: 'series-session',
    token: 'token',
    start_position: 91,
    markers: { markers: [{ marker_type: 'intro', start: 100, end: 120 }] },
  })
  const view = mount(GameVideo, {
    global: {
      mocks: { $t: (key) => key },
      stubs: {
        QBtn: false,
        QList: false,
        QSpinner: true,
        QIcon: true,
      },
    },
  })
  await view.vm.toggle()
  await view.get('.q-item').trigger('click')
  await flushPromises()
  expect(player.open).toHaveBeenCalledWith(
    expect.objectContaining({
      gameOverlay: true,
      itemGuid: 'ep',
      startPosition: 91,
      streamOffset: 91,
    }),
  )
  player.state.value = { position: 105, duration: 1000, loaded: true }
  await flushPromises()
  const bar = view.get('[data-move="video"]')
  await bar.get('.video-skip').trigger('click')
  expect(player.seek).toHaveBeenCalledWith(120)
  await bar.get('[aria-label="+10 s"]').trigger('click')
  expect(player.seek).toHaveBeenCalledWith(10, true)
  await bar.get('.play-video').trigger('click')
  expect(player.setPaused).toHaveBeenCalledWith(true)
  await bar.get('.sound').trigger('click')
  expect(mocks.playbackExtras).toHaveBeenCalledWith({ itemGuid: 'ep', muted: true })
  const target = view.get('.pip-target')
  const box = { left: 20, top: 25, width: 120, height: 68 }
  target.element.getBoundingClientRect = () => box
  Object.defineProperty(target.element, 'offsetParent', {
    value: { getBoundingClientRect: () => ({ left: 0, top: 0, width: 600, height: 300 }) },
  })
  target.element.setPointerCapture = vi.fn()
  const touch = { pointerId: 2, clientX: 40, clientY: 40 }
  await target.trigger('pointerdown', touch)
  await target.trigger('pointermove', { ...touch, clientX: 260 })
  expect(target.element.style.left).toBe('50%')
  expect(mocks.playbackExtras).toHaveBeenCalledWith({
    itemGuid: 'ep',
    bounds: {
      x: 20 / innerWidth,
      y: 25 / innerHeight,
      width: 120 / innerWidth,
      height: 68 / innerHeight,
    },
  })
  await target.trigger('pointerup', touch)
  expect(view.emitted('frame')[0][0].x).toBe(0.5)
  await view.setProps({ frame: { x: 0.5, y: 0.1, size: 145 } })
  expect(target.element.style.getPropertyValue('--pip-size')).toBe('1.45')
  expect(target.element.style.left).toBe('50%')
  expect(view.find('.video-controls').exists()).toBe(true)
  await target.trigger('pointerdown', touch)
  await target.trigger('pointerup', touch)
  expect(view.find('.video-controls').exists()).toBe(false)
  await view.vm.toggle()
  expect(view.find('.video-controls').exists()).toBe(true)
  expect(player.stop).not.toHaveBeenCalled()
  await player.onSeek(81, true)
  expect(mocks.startPlayback).toHaveBeenLastCalledWith(
    'ep',
    expect.objectContaining({ start_position: 81 }),
  )
  expect(player.open).toHaveBeenLastCalledWith(
    expect.objectContaining({ gameOverlay: true, startPaused: true }),
  )
  expect(view.get('[aria-label="player.previousEpisode"]').attributes('disabled')).toBeDefined()
  expect(mocks.startPlayback).toHaveBeenCalledTimes(2)
  await view.get('[aria-label="player.nextEpisode"]').trigger('click')
  await flushPromises()
  expect(mocks.startPlayback).toHaveBeenLastCalledWith(
    'second',
    expect.objectContaining({ start_position: 0 }),
  )
  await view.get('[aria-label="common.close"]').trigger('click')
  expect(mocks.saveViewingHistory).toHaveBeenCalledWith(
    expect.objectContaining({ progress_seconds: 105 }),
  )
  expect(mocks.stopStreaming).toHaveBeenCalledWith('series-session', 'token', false)
  view.unmount()
  expect(player.stop).toHaveBeenCalledTimes(1)
})
