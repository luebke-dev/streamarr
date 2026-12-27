import { expect, it, vi } from 'vitest'
import { getMcpAccess, createMcpKey, revokeMcpKey } from '../integrationService'

const api = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn() }))
vi.mock('src/shared/api/client', () => ({ api }))

it('never sends an owner or key type with personal requests', async () => {
  api.get.mockResolvedValue({ data: { keys: [] } })
  api.post.mockResolvedValue({ data: { guid: 'id' } })
  await getMcpAccess(null)
  await createMcpKey(null, 'Personal', ['control'])
  await revokeMcpKey('id', null)
  expect(api.get).toHaveBeenCalledWith('/api/api-keys/mcp/me')
  expect(api.post.mock.calls).toEqual([
    ['/api/api-keys/mcp/me', { name: 'Personal', mcp_permissions: ['control'] }],
    ['/api/api-keys/mcp/me/id/revoke'],
  ])
})
