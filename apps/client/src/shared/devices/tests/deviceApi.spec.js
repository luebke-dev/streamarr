import { beforeEach, expect, it, vi } from 'vitest'
import { api } from 'src/shared/api/client'
import { getMyDevices } from '../deviceApi'

vi.mock('src/shared/api/client', () => ({ api: { get: vi.fn() } }))
beforeEach(() => vi.resetAllMocks())

it('returns a flat list across pages for all consumers', async () => {
  const first = Array.from({ length: 100 }, (_, device_id) => ({ device_id }))
  const last = { device_id: 'mine' }
  api.get
    .mockResolvedValueOnce({ data: { items: first, total: 101 } })
    .mockResolvedValueOnce({ data: { items: [last], total: 101 } })
  expect(await getMyDevices()).toEqual([...first, last])
  expect(api.get).toHaveBeenLastCalledWith('/api/devices/me', {
    params: { page: 2, page_size: 100 },
  })
  expect(api.get).toHaveBeenCalledTimes(2)
})

it('stops at an empty page if devices were removed between requests', async () => {
  api.get.mockResolvedValueOnce({ data: { items: [], total: 1 } })
  expect(await getMyDevices()).toEqual([])
  expect(api.get).toHaveBeenCalledOnce()
})
