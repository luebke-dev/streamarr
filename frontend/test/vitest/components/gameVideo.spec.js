import { mount, flushPromises } from '@vue/test-utils'
import { it, expect, vi } from 'vitest'
import { shallowRef } from 'vue'
import GameVideo from 'src/components/GameVideo.vue'

const mocks = vi.hoisted(() => ({
  startPlayback: vi.fn(),
  stopStreaming: vi.fn(async () => {}),
  getPlaylistUrl: () => 'playlist',
  getContinueWatching: vi.fn(),
  saveViewingHistory: vi.fn(async () => {}),
}))
const player = { state: shallowRef({}), subscribe: vi.fn(), open: vi.fn(), stop: vi.fn() }
vi.mock('src/composables/useNativePlayback', () => ({ useNativePlayback: () => player }))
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
  view.vm.close()
  expect(mocks.saveViewingHistory).toHaveBeenCalledWith(
    expect.objectContaining({ progress_seconds: 105 }),
  )
  expect(mocks.stopStreaming).toHaveBeenCalledWith('series-session', 'token', false)
  view.unmount()
  expect(player.stop).toHaveBeenCalledTimes(1)
})
