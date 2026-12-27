import { api } from 'src/shared/api/client'

const root = '/api/integrations'

export async function getConnections() {
  return (await api.get(root + '/connections')).data
}

export async function createApiKey(name, scopes) {
  return (await api.post(root + '/keys', { name, scopes })).data.token
}

export async function disconnect(guid) {
  await api.delete(root + '/connections/' + guid)
}

export async function consentRequest(request) {
  return (await api.post(root + '/consent', { request })).data
}

export async function decideRequest(request, approve, scopes) {
  return (await api.post(root + '/decision', { request, approve, scopes: approve ? scopes : [] }))
    .data
}

const personal = '/api/api-keys/mcp/me'

export async function getMcpAccess(userGuid) {
  const request = userGuid
    ? api.get('/api/api-keys/mcp', { params: { user_guid: userGuid } })
    : api.get(personal)
  return (await request).data
}

export async function createMcpKey(userGuid, name, permissions = []) {
  const payload = { name, mcp_permissions: permissions }
  const request = userGuid
    ? api.post('/api/api-keys', { ...payload, scope: 'mcp', user_guid: userGuid })
    : api.post(personal, payload)
  return (await request).data
}

export async function revokeMcpKey(guid, userGuid) {
  const base = userGuid ? '/api/api-keys' : personal
  await api.post(`${base}/${guid}/revoke`)
}
