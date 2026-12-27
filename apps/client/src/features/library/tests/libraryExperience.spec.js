import { mount } from '@vue/test-utils'
import { expect, it, vi } from 'vitest'
import { nextTick } from 'vue'
import PlaybackChoices from 'src/features/library/details/PlaybackChoices.vue'
import { pageDefinition, savePageSections } from 'src/features/library/home/homeSections'
const api = vi.hoisted(() => ({ get: vi.fn(), put: vi.fn() }))

vi.mock('vue-i18n', () => ({ useI18n: () => ({ t: (key) => key, locale: 'de-DE' }) }))
vi.mock('src/shared/session/auth', () => ({
  useAuthStore: () => ({ audioLanguages: ['de', 'en'] }),
}))
vi.mock('src/shared/api/client', () => ({ api }))

it('edits definitions only and saves personal rows under the selected account page', async () => {
  const row = {
    guid: 'abc',
    section_type: 'favorites',
    config: {},
    title: 'Picks',
    is_enabled: false,
  }
  const section = { ...row, order_index: 41, rendered_items: [{ title: 'stale' }] }
  api.get.mockResolvedValue({ data: { sections: [section] } })
  expect(await pageDefinition('MOVIES')).toEqual([row])
  expect(api.get).toHaveBeenCalledWith('/api/page-layouts/media-type/movies', {})
  await savePageSections('MOVIES', [section])
  expect(api.put).toHaveBeenCalledWith('/api/users/me/display-preferences/library-movies', {
    preference_id: 'library-movies',
    custom: { sections: [row] },
  })
  await pageDefinition(null, true)
  expect(api.get).toHaveBeenCalledWith('/api/page-layouts/slug/home', {
    params: { defaults: true },
  })
  await savePageSections(null, null)
  expect(api.put).toHaveBeenCalledWith('/api/users/me/display-preferences/home', {
    preference_id: 'home',
    custom: {},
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
