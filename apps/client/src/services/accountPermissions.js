import { api } from 'src/boot/axios'

// Effective limits include the account, group and server-wide settings.
export async function accountPermissions() {
  const { data } = await api.get('/api/users/me/permissions')
  return data
}
