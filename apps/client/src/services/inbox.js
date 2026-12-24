import { api } from 'src/shared/api/client'
const base = '/api/notifications'
export const inbox = {
  async count() {
    return (await api.get(base + '/unread-count')).data.count
  },
  async list(limit) {
    return (await api.get(base + '/', { params: { limit } })).data
  },
  async read(id) {
    return (await api.put(base + '/' + id + '/read')).data
  },
  async detail(id) {
    return (await api.get(base + '/' + id)).data
  },
  async readAll() {
    await api.put(base + '/mark-all-read')
  },
  async remove(id) {
    await api.delete(base + '/' + id)
  },
}

// Only use identifiers that also appear in the signed-in user's live session list.
export function gameNotice(detail, sessions) {
  try {
    const data = JSON.parse(detail?.extra_data)
    if (data?.kind !== 'idle_game' || !data.session_id || !data.media_id) return null
    return {
      minutes: data.minutes,
      session: sessions.find(
        (s) => s.session_id === data.session_id && s.media_id === data.media_id,
      ),
    }
  } catch {
    return null
  }
}
