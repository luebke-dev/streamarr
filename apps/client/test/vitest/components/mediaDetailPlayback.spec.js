import { ref, effectScope, nextTick } from 'vue'
import { flushPromises, mount } from '@vue/test-utils'
import { expect, it, vi } from 'vitest'
import { useDetailPlayback } from 'src/composables/useDetailPlayback'
import MediaChildrenSection from 'src/components/MediaChildrenSection.vue'

const service = vi.hoisted(() => ({ loadMediaChildren: vi.fn(), loadMediaItem: vi.fn() }))
vi.mock('src/services/mediaService', () => service)
vi.mock('src/components/EpisodeListItem.vue', () => ({
  default: { props: ['episode'], template: '<span>{{ episode.title }}</span>' },
}))
vi.mock('src/components/MediaChildCard.vue', () => ({ default: {} }))
const seasons = [1, 2].map((n) => ({ guid: 's' + n, sequence_number: n }))
const setup = () => ({
  mediaItem: ref({ guid: 'a' }),
  isShow: ref(true),
  isSeason: ref(false),
  children: ref(seasons),
  availability: ref({ target_guid: 'ep', progress_seconds: 120 }),
  playbackData: ref({}),
  files: ref([]),
  playQuery: ref({}),
})
it('uses the exact play target, rejecting a late response from another series', async () => {
  let finish
  service.loadMediaItem
    .mockReturnValueOnce(
      new Promise((resolve) => {
        finish = resolve
      }),
    )
    .mockResolvedValueOnce({
      guid: 'next',
      parent_guid: 's2',
      sequence_number: 7,
      files: [{ duration: 2400 }],
    })
  const scope = effectScope()
  const state = setup()
  const vm = scope.run(() => useDetailPlayback(state))
  state.mediaItem.value = { guid: 'b' }
  state.availability.value = { target_guid: 'next', progress_seconds: 900 }
  await flushPromises()
  finish({ guid: 'ep', parent_guid: 's1', sequence_number: 1 })
  await flushPromises()
  expect(vm.episodeCode.value).toBe('S2 E7')
  expect(vm.progress.value).toEqual({ ratio: 0.375, minutes: 25 })
  scope.stop()
})
it('uses the selected film version and hides completed progress', () => {
  const scope = effectScope()
  const state = setup()
  state.isShow.value = false
  state.playbackData.value = { playback_position_seconds: 120 }
  state.files.value = [
    { guid: 'one', duration: 180 },
    { guid: 'two', duration: 360 },
  ]
  state.playQuery.value = { media_source_id: 'two' }
  const vm = scope.run(() => useDetailPlayback(state))
  expect(vm.progress.value.minutes).toBe(4)
  state.playbackData.value.is_played = true
  expect(vm.progress.value).toBeNull()
  scope.stop()
})
it('opens the current season and ignores stale episode lists after switching tabs', async () => {
  let finish
  service.loadMediaChildren
    .mockReturnValueOnce(
      new Promise((resolve) => {
        finish = resolve
      }),
    )
    .mockResolvedValueOnce([{ guid: 'first', title: 'Pilot' }])
  const tabs = { name: 'QTabs', template: '<div><slot /></div>' }
  const view = mount(MediaChildrenSection, {
    props: {
      isShow: true,
      mediaItem: { guid: 'series' },
      children: seasons,
      currentSeason: 's2',
      formatTrackDuration: String,
    },
    global: {
      mocks: { $t: (k) => k },
      stubs: { QTabs: tabs, QTab: true, QBtn: true, QTooltip: true, QLinearProgress: true },
    },
  })
  expect(service.loadMediaChildren).toHaveBeenCalledTimes(1)
  expect(service.loadMediaChildren).toHaveBeenCalledWith('s2', true)
  view.getComponent(tabs).vm.$emit('update:modelValue', 's1')
  await nextTick()
  finish([{ guid: 'old', title: 'Old season' }])
  await flushPromises()
  expect(view.text()).toContain('Pilot')
  expect(view.text()).not.toContain('Old season')
  view.unmount()
})
