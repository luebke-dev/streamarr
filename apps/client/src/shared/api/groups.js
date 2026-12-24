import { api } from 'src/shared/api/client'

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
