import { afterEach, expect, it, vi } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { createI18n } from 'vue-i18n'
import de from 'src/i18n/de-DE'
import MediaFileHistory from '../MediaFileHistory.vue'

const { request, dialog } = vi.hoisted(() => ({ request: vi.fn(), dialog: vi.fn() }))
vi.mock('src/shared/api/client', () => ({ api: { request } }))
vi.mock('quasar', async (real) => ({
  ...(await real()),
  useQuasar: () => ({ dialog, notify: vi.fn() }),
}))

let page
function response(event, other = {}) {
  return {
    data: {
      items: [
        {
          event,
          guid: 'backup',
          name: 'Episode.mkv',
          media_item_guid: 'episode',
          title: 'Example · S1E2 · Pilot',
          at: '2026-03-15T12:00:00Z',
          ...other,
        },
      ],
      total: 1,
      restorable: 1,
    },
  }
}
async function render() {
  page = mount(MediaFileHistory, {
    props: { item: { guid: 'series', title: 'Example' } },
    global: { plugins: [createI18n({ legacy: false, locale: 'de', messages: { de } })] },
  })
  await flushPromises()
}
afterEach(() => {
  page?.unmount()
  vi.clearAllMocks()
})

it('only restores a backup after confirmation and uses its actual episode instead of the show', async () => {
  let accept
  dialog.mockReturnValue({
    onOk: (next) => {
      accept = next
    },
  })
  request
    .mockResolvedValueOnce(response('favorite_cleanup'))
    .mockResolvedValueOnce(
      response('archive', { restore_until: '2027-01-03T00:00:00Z', saved_bytes: 2048 }),
    )
    .mockResolvedValueOnce({ data: { success: true } })
  await render()
  expect(request).toHaveBeenCalledWith(
    expect.objectContaining({
      url: '/api/acquisition/item/series/history',
      params: expect.objectContaining({ restorable: false }),
    }),
  )
  expect(page.text()).toContain(de.acquisition.files.eventsByType.favorite_cleanup)
  expect(page.text()).toContain('S1E2')
  expect(page.find('.timeline button').exists()).toBe(false)
  await page.findAll('.q-tab').at(-1).trigger('click')
  await flushPromises()
  expect(request).toHaveBeenLastCalledWith(
    expect.objectContaining({ params: expect.objectContaining({ restorable: true, page: 1 }) }),
  )
  await page.get('.timeline button').trigger('click')
  expect(request).toHaveBeenCalledTimes(2)
  expect(dialog).toHaveBeenCalledWith(
    expect.objectContaining({ message: expect.stringContaining('Episode.mkv') }),
  )
  await accept()
  expect(request).toHaveBeenLastCalledWith(
    expect.objectContaining({
      method: 'post',
      url: '/api/acquisition/item/episode/history/backup/restore',
    }),
  )
  expect(page.emitted('restored')).toHaveLength(1)
})
it('distinguishes removing language tracks from a video transcode', async () => {
  request.mockResolvedValueOnce(
    response('optimize', {
      transcoded: false,
      saved_bytes: 3200,
      audio_removed: 2,
      subtitles_removed: 1,
    }),
  )
  await render()
  expect(page.text()).toContain(de.acquisition.files.eventsByType.remux)
  expect(page.text()).not.toContain(de.acquisition.files.eventsByType.optimize)
  expect(page.get('.facts').text()).toContain('Tonspuren')
  expect(page.get('.facts').text()).toContain('Untertitel')
})
