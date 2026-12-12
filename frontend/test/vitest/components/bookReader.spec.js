import { mount, flushPromises } from '@vue/test-utils'
import { expect, it, vi } from 'vitest'
import BookReader from 'src/components/BookReader.vue'

const epub = vi.hoisted(() => vi.fn())
vi.mock('epubjs', () => ({ default: epub }))
vi.mock('src/services/mediaComponentsService', () => ({}))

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
    global: { stubs: { QBtn: true, QLinearProgress: true } },
  })
  try {
    await flushPromises()
    await vi.waitFor(() => expect(display).toHaveBeenCalled())
    expect(epub).toHaveBeenCalledWith(fileUrl, { openAs: 'epub' })
  } finally {
    wrapper.unmount()
  }
})
