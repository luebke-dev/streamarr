import { api } from 'boot/axios'
const path = '/api/users/me/display-preferences/home'
export async function readHomePreferences() {
  const { data } = await api.get(path)
  return data?.custom || {}
}
export function saveHomePreferences(custom) {
  return api.put(path, { custom, preference_id: 'home' })
}
// Only rearrange the authorized layout. New rows appear after explicitly sorted ones.
export function arrangeHome(sections, custom = {}, includeHidden = false) {
  const order = new Map((Array.isArray(custom.order) ? custom.order : []).map((id, i) => [id, i]))
  const hidden = new Set(Array.isArray(custom.hidden) ? custom.hidden : [])
  return sections
    .filter((s) => s.is_enabled && (includeHidden || !hidden.has(s.guid)))
    .sort((a, b) => (order.get(a.guid) ?? Infinity) - (order.get(b.guid) ?? Infinity))
}
