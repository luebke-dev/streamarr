import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, expect, it, vi } from 'vitest'
import { QToggle, QBtnToggle, QTabs, QTab, QSelect } from 'quasar'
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
    ...['resolution', 'progress', 'year', 'live_preview'].map((badge, z_order) => ({
      guid: 'continue-' + badge,
      ...(badge === 'live_preview'
        ? { preview: { card: 'live', hero: 'still', interval_seconds: 10, link: 'live' } }
        : {}),
      badge,
      enabled: true,
      media_scope: 'SHOW',
      continue_card: true,
      z_order,
    })),
    { guid: 'ebook', badge: 'format', enabled: true, media_scope: 'BOOK' },
    { guid: 'audio', badge: 'format', enabled: false, media_scope: 'AUDIOBOOK' },
  ])
})

async function render(library) {
  const page = mount(LibraryOverlays, {
    props: { library },
    global: { components: { QToggle, QBtnToggle, QTabs, QTab, QSelect } },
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

it('keeps Continue switches separate and shows episode quality and live state', async () => {
  const page = await render('shows')
  const tabs = page.getComponent(QTabs)
  tabs.vm.$emit('update:modelValue', 'continue')
  await flushPromises()
  const preview = page.getComponent(PosterBadges)
  expect(preview.props('badges')).toMatchObject({
    resolution: '1080p',
    resolution_counts: null,
    progress: 42,
  })
  expect(page.get('.continue-example').classes()).toContain('live-example')
  expect(page.get('.poster-caption').text()).toContain('2026')
  const switches = page.findAllComponents(QToggle)
  expect(switches).toHaveLength(3)
  for (const toggle of switches) await toggle.trigger('click')
  await flushPromises()
  expect(preview.props('badges')).toMatchObject({ resolution: null, progress: null })
  expect(page.get('.continue-example').classes()).toContain('live-example')
  expect(page.get('.poster-caption').text()).not.toContain('2026')
  expect(svc.updateOverlayTemplate.mock.calls.map(([id]) => id)).toEqual([
    'continue-resolution',
    'continue-progress',
    'continue-year',
  ])
  tabs.vm.$emit('update:modelValue', 'poster')
  await flushPromises()
  expect(page.getComponent(PosterBadges).props('badges').resolution).toBe('1080p')
  expect(page.getComponent(QToggle).props('modelValue')).toBe(true)
  page.unmount()
})

it('keeps scene timing out of poster fields and saves one library through its preview switch', async () => {
  const page = await render('shows')
  page.getComponent(QTabs).vm.$emit('update:modelValue', 'preview')
  await flushPromises()
  const selects = page.findAllComponents(QSelect)
  expect(selects.map((f) => f.props('modelValue'))).toEqual(['live', 'still', 10, 'live'])
  const row = (await svc.listOverlayTemplates()).find((r) => r.badge === 'live_preview')
  const preview = { ...row.preview, interval_seconds: 30 }
  svc.updateOverlayTemplate.mockResolvedValueOnce({ ...row, preview })
  selects[2].vm.$emit('update:modelValue', 30)
  await flushPromises()
  expect(svc.updateOverlayTemplate).toHaveBeenCalledWith(row.guid, { preview })
  expect(selects[2].props('modelValue')).toBe(30)
  svc.updateOverlayTemplate.mockRejectedValueOnce(new Error())
  selects[3].vm.$emit('update:modelValue', 'off')
  await flushPromises()
  expect(svc.notify).toHaveBeenCalledWith(expect.objectContaining({ type: 'negative' }))
  expect(selects[3].props('modelValue')).toBe('live')
  page.unmount()
})
