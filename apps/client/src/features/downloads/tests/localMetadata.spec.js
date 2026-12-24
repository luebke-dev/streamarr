import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { syncLocalMetadata } from 'src/features/downloads/localMetadata'

const mocks = vi.hoisted(() => ({ get: vi.fn(), read: vi.fn(), save: vi.fn() }))
vi.mock('src/shared/api/client', () => ({ api: { get: mocks.get } }))
vi.mock('src/shared/api/apiCacheStorage', () => ({
  catalogEntry: mocks.read,
  saveCatalogPage: mocks.save,
}))
vi.mock('src/features/downloads/offlineLibrary', () => ({ offlineScope: () => null }))
beforeEach(() => {
  vi.stubGlobal('indexedDB', {})
  vi.resetAllMocks()
  mocks.get.mockResolvedValueOnce({ data: Array(16).fill('current') })
  mocks.read.mockImplementation((scope, prefix) => (prefix === 'a' ? 'old' : 'current'))
})
afterEach(() => vi.unstubAllGlobals())

it('only replaces the changed UUID range after the final page', async () => {
  mocks.get.mockResolvedValueOnce({ data: { items: [{ guid: 'a1' }], next_cursor: 'a1' } })
  mocks.get.mockResolvedValueOnce({ data: { items: [{ guid: 'ab' }], next_cursor: null } })
  await syncLocalMetadata('scope', new AbortController().signal)
  expect(mocks.get).toHaveBeenCalledTimes(3)
  expect(mocks.get.mock.calls[2][1].params).toEqual({ after: 'a1', bucket: 10 })
  expect(mocks.save).toHaveBeenCalledExactlyOnceWith(
    'scope',
    'a',
    [{ guid: 'a1' }, { guid: 'ab' }],
    'current',
    expect.any(Function),
  )
})

it('preserves the previous range if interrupted or if the account changes', async () => {
  const controller = new AbortController()
  mocks.get.mockResolvedValueOnce({ data: { items: [{ guid: 'a1' }], next_cursor: 'a1' } })
  mocks.get.mockImplementationOnce(() => {
    controller.abort()
    return { data: { items: [], next_cursor: null } }
  })
  await syncLocalMetadata('scope', controller.signal)
  expect(mocks.save).not.toHaveBeenCalled()
})

it('removes titles when the server no longer grants library access', async () => {
  mocks.get.mockResolvedValueOnce({ data: { items: [], next_cursor: null } })
  await syncLocalMetadata('scope', new AbortController().signal)
  expect(mocks.save).toHaveBeenCalledExactlyOnceWith(
    'scope',
    'a',
    [],
    'current',
    expect.any(Function),
  )
})
