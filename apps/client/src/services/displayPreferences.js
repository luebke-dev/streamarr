import { api } from 'boot/axios'
import { invalidateApiCache } from 'src/composables/useApiResponseCache'

// All three Quasar clients share the same account preferences.
export function displayPreferences(id) {
  const path = '/api/users/me/display-preferences/' + encodeURIComponent(id)
  return {
    path,
    async read() {
      const { data } = await api.get(path)
      return data?.custom || {}
    },
    async save(custom) {
      const result = await api.put(path, { preference_id: id, custom })
      invalidateApiCache(path)
      return result
    },
  }
}
