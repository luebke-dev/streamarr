import { it, expect, vi } from 'vitest'
import { ref, effectScope, nextTick } from 'vue'
import { mergeSearchHits } from 'src/features/search/mergeSearchHits'
import { usePersonResults } from 'src/features/library/people/usePersonResults'
const api = vi.hoisted(() => ({ get: vi.fn() }))
vi.mock('src/shared/api/client', () => ({ api }))

it('keeps namesakes and different media types while preferring local hits', () => {
  const film = { title: 'X', type: 'movies', tmdb_id: 7 }
  const local = { ...film, id: 'local', in_library: true }
  const series = { ...film, type: 'shows' }
  const other = { ...film, tmdb_id: 8 }
  expect(mergeSearchHits([film], [local, series, other])).toEqual([local, series, other])
})
it('ignores outdated person results and clears them for filtered searches', async () => {
  const query = ref('Lee')
  const filtered = ref(false)
  let release
  api.get
    .mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          release = resolve
        }),
    )
    .mockResolvedValueOnce({ data: ['New'] })
  const scope = effectScope()
  const result = scope.run(() => usePersonResults(query, filtered))
  query.value = 'New'
  await nextTick()
  release({ data: ['Lee'] })
  await nextTick()
  expect(result.value).toEqual(['New'])
  filtered.value = true
  await nextTick()
  expect(result.value).toEqual([])
  scope.stop()
})
