import { beforeEach, expect, it, vi } from 'vitest'
import { api } from 'src/shared/api/client'
import { useLayoutOptions } from '../useLayoutOptions'

vi.mock('src/shared/api/client', () => ({ api: { get: vi.fn() } }))
vi.mock('src/shared/utils/logger', () => ({ logger: { error: vi.fn() } }))

beforeEach(() => {
  api.get.mockReset().mockImplementation(async (path, { params } = {}) => {
    if (path === '/api/genres') return { data: [{ id: 2, name: 'Drama' }] }
    if (path === '/api/platforms') return { data: [{ id: 7, name: 'Console' }] }
    if (path === '/api/lists') {
      const items =
        params.page === 1
          ? Array.from({ length: 100 }, (_, guid) => ({ guid }))
          : [{ guid: 'last', name: 'Books' }]
      return { data: { items, total: 101 } }
    }
    throw new Error('Unexpected request')
  })
})

it('shares reference data across editor openings and reads lists beyond the first page', async () => {
  const options = useLayoutOptions()
  await Promise.all([options.loadReferenceData(), options.loadReferenceData()])
  await options.loadReferenceData()
  expect(options.genreOptions.value).toEqual([{ value: 2, label: 'Drama' }])
  expect(options.platformOptions.value).toEqual([{ value: 7, label: 'Console' }])
  expect(options.listOptions.value[100]).toEqual({ value: 'last', label: 'Books' })
  expect(api.get).toHaveBeenCalledWith('/api/lists', { params: { page: 2, per_page: 100 } })
  expect(api.get).toHaveBeenCalledTimes(4)
})

it('retries after a failed options request', async () => {
  const options = useLayoutOptions()
  api.get.mockRejectedValueOnce(new Error('offline'))
  await options.loadReferenceData()
  expect(options.genreOptions.value).toEqual([])
  await options.loadReferenceData()
  expect(options.genreOptions.value[0].value).toBe(2)
})
