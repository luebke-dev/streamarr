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
  getNativePlayer: () => ({ skipAction: mocks.skipAction }),
}))
const mocks = vi.hoisted(() => ({
  skipAction: vi.fn(async () => {}),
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
        QBtn: true,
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
  expect(mocks.skipAction).toHaveBeenCalledWith('player.skipIntro', 120)
  await player.onSeek(81, true)
  expect(mocks.startPlayback).toHaveBeenLastCalledWith(
    'ep',
    expect.objectContaining({ start_position: 81 }),
  )
  expect(player.open).toHaveBeenLastCalledWith(
    expect.objectContaining({ gameOverlay: true, startPaused: true }),
  )
  await player.onAction({ action: 'previous' })
  expect(mocks.startPlayback).toHaveBeenCalledTimes(2)
  await player.onAction({ action: 'next' })
  expect(mocks.startPlayback).toHaveBeenLastCalledWith(
    'second',
    expect.objectContaining({ start_position: 0 }),
  )
  view.vm.close()
  expect(mocks.saveViewingHistory).toHaveBeenCalledWith(
    expect.objectContaining({ progress_seconds: 105 }),
  )
  expect(mocks.stopStreaming).toHaveBeenCalledWith('series-session', 'token', false)
  view.unmount()
  expect(player.stop).toHaveBeenCalledTimes(1)
})
