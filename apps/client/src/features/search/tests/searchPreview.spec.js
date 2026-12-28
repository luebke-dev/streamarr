import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { effectScope, nextTick, ref } from 'vue'
import { searchWithPreview } from '../searchPreview'
import { useSearchFilterOptions } from '../useSearchFilterOptions'

const api = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn() }))
vi.mock('src/shared/api/client', () => ({ api }))

const query = { query: 'space', page: 1, per_page: 50, with_facets: true }
const early = { hits: [{ title: 'Früh', type: 'movies' }] }
const final = { hits: [...early.hits, { title: 'Book', type: 'books' }] }
const signal = () => new AbortController().signal
const bytes = (data) => new TextEncoder().encode(JSON.stringify(data) + '\n')
function streamed() {
  let receiver
  const stream = new ReadableStream({
    start(controller) {
      receiver = controller
    },
  })
  api.post.mockResolvedValueOnce({
    data: stream,
    headers: { 'content-type': 'application/x-ndjson' },
  })
  return receiver
}

beforeEach(() => {
  vi.useFakeTimers()
  api.get.mockReset()
  api.post.mockReset()
})
afterEach(() => vi.useRealTimers())

it('shows provider previews across UTF-8 chunk boundaries and waits for the full page', async () => {
  const receiver = streamed()
  const show = vi.fn()
  const pending = searchWithPreview(query, signal(), show)
  for (const byte of bytes({ preview: early })) receiver.enqueue(new Uint8Array([byte]))
  await vi.advanceTimersByTimeAsync(800)
  expect(show).toHaveBeenCalledExactlyOnceWith(early)
  expect(api.post).toHaveBeenCalledTimes(1)
  receiver.enqueue(bytes({ result: final }))
  receiver.close()
  expect(await pending).toEqual(final)
})

it('works with normal JSON, including age-filtered responses', async () => {
  api.post.mockResolvedValueOnce({ data: new Response(JSON.stringify(final)).body, headers: {} })
  const show = vi.fn()
  expect(await searchWithPreview(query, signal(), show)).toEqual(final)
  await vi.advanceTimersByTimeAsync(800)
  expect(api.post).toHaveBeenCalledTimes(1)
  expect(show).not.toHaveBeenCalled()
})

it('cancels the optional local query as soon as the real results arrive', async () => {
  const receiver = streamed()
  let completeLocal
  api.post.mockImplementationOnce(() => new Promise((resolve) => (completeLocal = resolve)))
  const show = vi.fn()
  const pending = searchWithPreview({ ...query, media_type: 'MOVIES' }, signal(), show)
  await vi.advanceTimersByTimeAsync(300)
  const [url, body, options] = api.post.mock.calls[1]
  expect(url).toBe('/api/search/local')
  expect(body).toMatchObject({
    query: 'space',
    media_type: 'MOVIES',
    with_facets: false,
    per_page: 12,
  })
  receiver.enqueue(bytes({ result: final }))
  expect(await pending).toEqual(final)
  expect(options.signal.aborted).toBe(true)
  completeLocal({ data: early })
  await nextTick()
  expect(show).not.toHaveBeenCalled()
})

it('stops reading and cancels pending work on query change', async () => {
  streamed()
  const controller = new AbortController()
  const show = vi.fn()
  const pending = searchWithPreview(query, controller.signal, show)
  await vi.advanceTimersByTimeAsync(20)
  controller.abort()
  await pending
  await vi.advanceTimersByTimeAsync(800)
  expect(show).not.toHaveBeenCalled()
  expect(api.post).toHaveBeenCalledTimes(1)
})

it('never accepts a truncated preview as a complete result', async () => {
  const receiver = streamed()
  const show = vi.fn()
  const pending = searchWithPreview(query, signal(), show)
  receiver.enqueue(bytes({ preview: early }))
  receiver.close()
  await expect(pending).rejects.toThrow('Incomplete')
  expect(show).toHaveBeenCalledExactlyOnceWith(early)
})

it.each([{ page: 2 }, { query: '' }])(
  'skips previews when browsing or paging %o',
  async (change) => {
    api.post.mockResolvedValueOnce({ data: final })
    const payload = { ...query, ...change }
    const token = signal()
    expect(await searchWithPreview(payload, token, vi.fn())).toBe(final)
    expect(api.post).toHaveBeenCalledExactlyOnceWith('/api/search/', payload, { signal: token })
  },
)

it.each([
  { availability: 'local' },
  { availability: 'missing_favorites' },
  { genre_id: 10, page: 2 },
  { is_favorite: true, media_type: 'MUSIC' },
  { for_you: true, media_type: 'SHOWS' },
  { list_guid: 'c4b03ca4-7336-4189-bcb6-69caea64df62', page: 2 },
  { has_trailer: true, media_type: 'MOVIES' },
  { has_poster: false },
])('uses catalog search when refining a scoped row with text %o', async (filters) => {
  api.post.mockResolvedValueOnce({ data: final })
  const payload = { ...query, ...filters }
  const token = signal()
  expect(await searchWithPreview(payload, token, vi.fn())).toBe(final)
  expect(api.post).toHaveBeenCalledExactlyOnceWith('/api/search/local', payload, { signal: token })
})

it('loads labels on demand, shares the in-flight lookup and resets narrowed options', async () => {
  const scope = effectScope()
  try {
    const filters = ref({ media_type: 'MOVIES' })
    const expanded = ref(false)
    const { options, filterGenreOptions } = scope.run(() =>
      useSearchFilterOptions(expanded, filters),
    )
    expect(api.get).not.toHaveBeenCalled()
    let finish
    api.get.mockImplementationOnce(() => new Promise((resolve) => (finish = resolve)))
    filters.value.genre_ids = [1]
    await nextTick()
    expanded.value = true
    await nextTick()
    expect(api.get).toHaveBeenCalledTimes(1)
    finish({
      data: {
        genres: [
          { name: 'Action', id: 1 },
          { name: 'Comedy', id: 2 },
        ],
      },
    })
    await vi.advanceTimersByTimeAsync(1)
    filterGenreOptions('comed', (fn) => fn())
    expect(options.genreOptions).toEqual([{ label: 'Comedy', value: 2 }])
    expanded.value = false
    await nextTick()
    expect(options.genreOptions).toHaveLength(2)
    expect(api.get).toHaveBeenCalledTimes(1)
  } finally {
    scope.stop()
  }
})
