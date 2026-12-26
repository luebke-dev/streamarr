import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, expect, it, vi } from 'vitest'
import { QToggle, QBtnToggle } from 'quasar'
import LibraryOverlays from '../LibraryOverlays.vue'
import PosterBadges from 'src/features/library/artwork/PosterBadges.vue'

const svc = vi.hoisted(() => ({
  listOverlayTemplates: vi.fn(),
  updateOverlayTemplate: vi.fn(),
  notify: vi.fn(),
}))
vi.mock('../overlayService', () => svc)
vi.mock('vue-i18n', () => ({ useI18n: () => ({ t: (key) => key }) }))
vi.mock('quasar', async (original) => ({
  ...(await original()),
  useQuasar: () => ({ notify: svc.notify }),
}))

beforeEach(() => {
  vi.clearAllMocks()
  svc.listOverlayTemplates.mockResolvedValue([
    { guid: 'film', badge: 'resolution', enabled: false, media_scope: 'MOVIE' },
    { guid: 'series', badge: 'resolution', enabled: true, media_scope: 'SHOW' },
    { guid: 'ebook', badge: 'format', enabled: true, media_scope: 'BOOK' },
    { guid: 'audio', badge: 'format', enabled: false, media_scope: 'AUDIOBOOK' },
  ])
})

async function render(library) {
  const page = mount(LibraryOverlays, {
    props: { library },
    global: { components: { QToggle, QBtnToggle } },
  })
  await flushPromises()
  return page
}

it('uses the real poster preview and changes only the chosen library flag', async () => {
  const page = await render('shows')
  const preview = page.getComponent(PosterBadges)
  expect(preview.props('badges').resolution_counts).toEqual({ '1080p': 9, '4K': 1 })
  expect(page.findAllComponents(QToggle)).toHaveLength(1)
  await page.getComponent(QToggle).trigger('click')
  await flushPromises()
  expect(svc.updateOverlayTemplate).toHaveBeenCalledExactlyOnceWith('series', { enabled: false })
  expect(preview.props('badges').resolution).toBeNull()
  expect(preview.props('badges').resolution_counts).toBeNull()
  page.unmount()
})

it('restores a failed change and separates books from audiobooks', async () => {
  const page = await render('books')
  expect(page.getComponent(PosterBadges).props('badges').format).toBeTruthy()
  page.getComponent(QBtnToggle).vm.$emit('update:modelValue', 'AUDIOBOOK')
  await flushPromises()
  const preview = page.getComponent(PosterBadges)
  expect(preview.props('badges').format).toBeNull()
  svc.updateOverlayTemplate.mockRejectedValueOnce(new Error('offline'))
  await page.getComponent(QToggle).trigger('click')
  await flushPromises()
  expect(svc.updateOverlayTemplate).toHaveBeenCalledExactlyOnceWith('audio', { enabled: true })
  expect(preview.props('badges').format).toBeNull()
  expect(svc.notify).toHaveBeenCalledOnce()
  page.unmount()
})
