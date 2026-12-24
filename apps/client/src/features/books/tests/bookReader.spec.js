import { mount, flushPromises } from '@vue/test-utils'
import { expect, it, vi } from 'vitest'
import BookReader from 'src/features/books/BookReader.vue'

const epub = vi.hoisted(() => vi.fn())
vi.mock('epubjs', () => ({ default: epub }))
vi.mock('src/services/mediaComponentsService', () => ({
  getBookViewingHistory: vi.fn(),
  saveViewingHistory: vi.fn(),
}))

it('opens the extensionless streaming endpoint as an EPUB archive', async () => {
  const display = vi.fn()
  epub.mockReturnValue({
    ready: Promise.resolve(),
    locations: { generate: vi.fn() },
    renderTo: () => ({ on: vi.fn(), themes: { default: vi.fn() }, display, destroy: vi.fn() }),
    destroy: vi.fn(),
  })
  const fileUrl = '/api/stream/book/file?token=sample'
  const wrapper = mount(BookReader, {
    props: { fileUrl, format: 'epub' },
    global: { mocks: { $t: (key) => key }, stubs: { QBtn: true, QLinearProgress: true } },
  })
  try {
    await flushPromises()
    await vi.waitFor(() => expect(display).toHaveBeenCalled())
    expect(epub).toHaveBeenCalledWith(fileUrl, { openAs: 'epub' })
  } finally {
    wrapper.unmount()
  }
})

it.each(['move', 'restore', 'slow index', 'reflow', 'previous page'])(
  'restores a CFI and only writes on close after navigation (%s)',
  async (mode) => {
    const { getBookViewingHistory, saveViewingHistory } =
      await import('src/services/mediaComponentsService')
    saveViewingHistory.mockClear()
    getBookViewingHistory.mockResolvedValue({ items: [{ reading_cfi: 'epubcfi(/6/2)' }] })
    const display = vi.fn()
    const fontSize = vi.fn()
    const percentageFromCfi = vi.fn(() => 0.3421)
    const listeners = {}
    const index = Promise.withResolvers()
    epub.mockReturnValue({
      ready: Promise.resolve(),
      navigation: {
        toc: [
          {
            label: 'Overview',
            href: 'chapter.xhtml',
            subitems: [{ label: 'Part 1', href: 'chapter.xhtml#part' }],
          },
        ],
      },
      locations: {
        generate: () => (mode === 'slow index' ? index.promise : undefined),
        percentageFromCfi,
      },
      renderTo: () => ({
        epubcfi: { compare: (a, b) => a.localeCompare(b) },
        on: (event, fn) => {
          listeners[event] = fn
        },
        themes: { default: vi.fn(), fontSize },
        display,
      }),
      destroy: vi.fn(),
    })
    const wrapper = mount(BookReader, {
      props: { fileUrl: '/book', mediaGuid: 'first', format: 'epub' },
      global: { mocks: { $t: (key) => key }, stubs: { QBtn: true, QLinearProgress: true } },
    })
    await vi.waitFor(() => expect(display).toHaveBeenCalledWith('epubcfi(/6/2)'))
    listeners.relocated({
      start: { cfi: mode === 'reflow' ? 'epubcfi(/6/1)' : 'epubcfi(/6/2)' },
      end: { cfi: 'epubcfi(/6/4)' },
    })
    if (mode === 'restore' || mode === 'reflow') {
      expect(percentageFromCfi).toHaveBeenLastCalledWith('epubcfi(/6/2)')
      wrapper.unmount()
      expect(saveViewingHistory).not.toHaveBeenCalled()
      return
    }
    if (mode === 'previous page') {
      listeners.relocated({ start: { cfi: 'epubcfi(/6/1)' }, end: { cfi: 'epubcfi(/6/2)' } })
      wrapper.unmount()
      expect(saveViewingHistory).toHaveBeenCalledWith(
        expect.objectContaining({ extra_data: '{"cfi":"epubcfi(/6/1)"}' }),
      )
      return
    }
    await wrapper.get('select').setValue('1')
    expect(display).toHaveBeenCalledWith('chapter.xhtml#part')
    await wrapper.get('[aria-label="bookReader.appearance"]').trigger('click')
    await wrapper.get('[aria-label="bookReader.larger"]').trigger('click')
    expect(fontSize).toHaveBeenCalledWith('125%')
    listeners.relocated({ start: { cfi: 'epubcfi(/6/6)' }, end: { cfi: 'epubcfi(/6/8)' } })
    if (mode === 'slow index') {
      await vi.waitFor(() => expect(saveViewingHistory).toHaveBeenCalledOnce(), { timeout: 2000 })
      index.resolve()
      await flushPromises()
    }
    wrapper.unmount()
    expect(saveViewingHistory).toHaveBeenLastCalledWith(
      expect.objectContaining({
        content_guid: 'first',
        progress_percentage: 34.21,
        extra_data: '{"cfi":"epubcfi(/6/6)"}',
      }),
    )
  },
)
