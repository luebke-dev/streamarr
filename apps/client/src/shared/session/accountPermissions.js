import { api } from 'src/shared/api/client'

// Effective limits include the account, group and server-wide settings.
export async function accountPermissions() {
  const { data } = await api.get('/api/users/me/permissions')
  return data
}
