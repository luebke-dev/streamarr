import { expect, it, vi } from 'vitest'
import * as overlays from 'src/features/admin/overlays/overlayService'
import * as smart from 'src/features/admin/collections/smartCollectionService'
import * as mass from 'src/features/admin/collections/massOperationService'

const api = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn(), patch: vi.fn(), delete: vi.fn() }))
vi.mock('src/shared/api/client', () => ({ api }))

it.each([
  [overlays, 'OverlayTemplate', '/api/overlays'],
  [smart, 'SmartCollection', '/api/smart-collections'],
  [mass, 'MassOperation', '/api/mass-operations'],
])('preserves the $1 editor contract', async (service, name, base) => {
  const data = { name: 'test' }
  api.get.mockResolvedValueOnce({ data: [data] })
  api.post.mockResolvedValueOnce({ data })
  api.patch.mockResolvedValueOnce({ data })
  expect(await service['list' + name + 's']()).toEqual([data])
  expect(api.get).toHaveBeenCalledWith(base, { params: {} })
  expect(await service['create' + name](data)).toEqual(data)
  expect(api.post).toHaveBeenCalledWith(base, data)
  expect(await service['update' + name]('id', data)).toEqual(data)
  expect(api.patch).toHaveBeenCalledWith(base + '/id', data)
  await service['delete' + name]('id')
  expect(api.delete).toHaveBeenCalledWith(base + '/id')
})
