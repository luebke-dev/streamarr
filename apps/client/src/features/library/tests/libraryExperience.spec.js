import { mount } from '@vue/test-utils'
import { expect, it, vi } from 'vitest'
import { nextTick } from 'vue'
import PlaybackChoices from 'src/features/library/details/PlaybackChoices.vue'
import {
  arrangeHome,
  readHomePreferences,
  saveHomePreferences,
} from 'src/features/library/home/homeSections'
const api = vi.hoisted(() => ({ get: vi.fn(), put: vi.fn() }))

vi.mock('vue-i18n', () => ({ useI18n: () => ({ t: (key) => key, locale: 'de-DE' }) }))
vi.mock('src/shared/session/auth', () => ({
  useAuthStore: () => ({ audioLanguages: ['de', 'en'] }),
}))
vi.mock('src/shared/api/client', () => ({ api }))

it('orders only enabled rows, preserves defaults and appends new rows', () => {
  const rows = ['a', 'b', 'c', 'd', 'e'].map((guid) => ({ guid, is_enabled: guid !== 'b' }))
  const custom = { order: ['b', 'c', 'missing', 'a'], hidden: ['d'] }
  expect(arrangeHome(rows, custom).map((r) => r.guid)).toEqual(['c', 'a', 'e'])
  expect(arrangeHome(rows, custom, true).map((r) => r.guid)).toEqual(['c', 'a', 'd', 'e'])
  expect(arrangeHome(rows, {}).map((r) => r.guid)).toEqual(['a', 'c', 'd', 'e'])
})
it('uses account display preferences for the home view only', async () => {
  const custom = { order: ['foo'], hidden: [] }
  api.get.mockResolvedValue({ data: { custom } })
  expect(await readHomePreferences()).toEqual(custom)
  await saveHomePreferences(custom)
  expect(api.put).toHaveBeenCalledWith('/api/users/me/display-preferences/home', {
    preference_id: 'home',
    custom,
  })
})
const files = [
  {
    guid: 'first',
    duration: 600,
    probe_data: JSON.stringify({
      audio_streams: [
        { language: 'eng', index: 1 },
        { language: 'deu', index: 4 },
      ],
      subtitle_streams: [{ language: 'eng', index: 6 }],
    }),
  },
  { guid: 'second', probe_data: 'invalid' },
]
it('uses relative track indices and clears incompatible tracks on version change', async () => {
  const view = mount(PlaybackChoices, { props: { files } })
  const latest = () => view.emitted('change').at(-1)[0]
  expect(latest()).toEqual({ media_source_id: 'first', audio_stream_index: 1 })
  expect(view.text()).toContain('Deutsch')
  view.vm.$.setupState.subIndex = 0
  await nextTick()
  expect(latest().subtitle_stream_index).toBe(0)
  view.vm.$.setupState.source = 1
  await nextTick()
  expect(latest()).toEqual({ media_source_id: 'second' })
  view.unmount()
})
it('honours the saved audio track including zero', () => {
  const view = mount(PlaybackChoices, {
    props: { files, userData: { selected_audio_track_index: 0 } },
  })
  expect(view.emitted('change')[0][0].audio_stream_index).toBe(0)
  view.unmount()
})
