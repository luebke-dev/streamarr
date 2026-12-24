import { api } from 'boot/axios'

// --- Users ---

export async function getUsers(params, signal) {
  const response = await api.get('/api/users', { params, signal })
  return response.data
}

export async function getUser(guid) {
  const response = await api.get(`/api/users/${guid}`)
  return response.data
}

export async function createUser(userData) {
  const response = await api.post('/api/users', userData)
  return response.data
}

export async function updateUser(guid, userData) {
  const response = await api.put(`/api/users/${guid}`, userData)
  return response.data
}

export async function setUserAgeLimit(guid, age) {
  const response = await api.put(`/api/users/${guid}/parental-control`, { parental_max_age: age })
  return response.data.parental_max_age
}

export async function updateUserPassword(guid, payload) {
  const response = await api.put(`/api/users/${guid}/password`, payload)
  return response.data
}

export async function deleteUser(guid) {
  const response = await api.delete(`/api/users/${guid}`)
  return response.data
}

// --- Account detail panels ---

export async function getUserStats(guid) {
  const { data } = await api.get('/api/users/' + guid + '/stats')
  return data
}

export async function getUserViewingHistory(guid, page, perPage) {
  const { data } = await api.get('/api/users/' + guid + '/viewing-history', {
    params: { page, per_page: perPage },
  })
  return data
}

export async function getUserInvites(guid, page, perPage) {
  const { data } = await api.get('/api/users/' + guid + '/invites', {
    params: { page, per_page: perPage },
  })
  return data
}

export async function getUserFriendships(guid) {
  const { data } = await api.get('/api/users/' + guid + '/friendships')
  return data
}

export async function getUserDevices(guid, page, pageSize) {
  const { data } = await api.get('/api/devices/user/' + guid, {
    params: { page, page_size: pageSize },
  })
  return data
}

export async function getUserLists(guid, page, perPage) {
  const { data } = await api.get('/api/lists/users/' + guid + '/lists', {
    params: { page, per_page: perPage },
  })
  return data
}

// --- User permission overrides ---

export async function getUserPermissionOverrides(guid) {
  const response = await api.get(`/api/users/${guid}/permission-overrides`)
  return response.data
}

export async function updateUserPermissionOverrides(guid, payload) {
  const response = await api.put(`/api/users/${guid}/permission-overrides`, payload)
  return response.data
}

// --- User playback preferences ---

export async function getUserPlaybackPreferences(guid) {
  const response = await api.get(`/api/users/${guid}/playback-preferences`)
  return response.data
}

export async function updateUserPlaybackPreferences(guid, payload) {
  const response = await api.put(`/api/users/${guid}/playback-preferences`, payload)
  return response.data
}

// --- Groups ---

export async function getGroups(params, signal) {
  const response = await api.get('/api/groups', { params, signal })
  return response.data
}

// Selectors need the complete list of active groups, whereas the admin
// directory explicitly requests individual pages and includes inactive ones.
export async function getActiveGroups() {
  const groups = []
  const limit = 100
  while (true) {
    const page = await getGroups({ limit, skip: groups.length })
    groups.push(...page)
    if (page.length < limit) return groups
  }
}

export async function getUserGroupIds(guid) {
  const { data } = await api.get('/api/groups/user/' + guid)
  return data.group_ids
}

export async function setGroupMembership(userId, groupId, member) {
  const data = { user_id: userId, group_id: groupId }
  if (member) await api.post('/api/groups/assign', data)
  else await api.delete('/api/groups/assign', { data })
}

export async function getGroup(guid) {
  const response = await api.get(`/api/groups/${guid}`)
  return response.data
}

export async function createGroup(payload) {
  const response = await api.post('/api/groups', payload)
  return response.data
}

export async function updateGroup(guid, payload) {
  const response = await api.patch(`/api/groups/${guid}`, payload)
  return response.data
}

export async function deleteGroup(guid) {
  const response = await api.delete(`/api/groups/${guid}`)
  return response.data
}

export async function getUserEffectivePermissions(guid) {
  const response = await api.get(`/api/groups/user/${guid}/effective-permissions`)
  return response.data
}

// --- Invites ---

export async function getInvites(params) {
  const response = await api.get('/api/invites', { params })
  return response.data
}

export async function createInvite(inviteData) {
  const response = await api.post('/api/invites', inviteData)
  return response.data
}

export async function updateInvite(guid, inviteData) {
  const response = await api.put(`/api/invites/${guid}`, inviteData)
  return response.data
}

export async function deleteInvite(guid) {
  const response = await api.delete(`/api/invites/${guid}`)
  return response.data
}

export async function cleanupInvites() {
  const response = await api.post('/api/invites/cleanup')
  return response.data
}

// MCP uses the existing per-user API key lifecycle with its own explicit grants.
export async function getMcpAccess(userGuid) {
  return (await api.get('/api/api-keys/mcp', { params: { user_guid: userGuid } })).data
}

export async function createMcpKey(userGuid, name, permissions = []) {
  return (
    await api.post('/api/api-keys', {
      scope: 'mcp',
      user_guid: userGuid,
      name,
      mcp_permissions: permissions,
    })
  ).data
}

export async function revokeMcpKey(guid) {
  await api.post(`/api/api-keys/${guid}/revoke`)
}
