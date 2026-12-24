import { api } from 'src/shared/api/client'

// These admin editors use the same unpaginated list and GUID-based PATCH contract.
export function adminResource(base) {
  return {
    async list(params = {}) {
      const { data } = await api.get(base, { params })
      return data
    },
    async create(payload) {
      const { data } = await api.post(base, payload)
      return data
    },
    async update(guid, payload) {
      const { data } = await api.patch(`${base}/${guid}`, payload)
      return data
    },
    async remove(guid) {
      await api.delete(`${base}/${guid}`)
    },
  }
}
