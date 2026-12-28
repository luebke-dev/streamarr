// The identifier only selects a review for the next explicit Play action.
// The server checks its owner, media and state. No grants in URLs, persistent
// settings or remote commands. Seeking must match the server session as well.
let selected
const sessions = new Map()
const readers = new Map()
const startWindow = 30 * 60 * 1000

export function selectApproval(guid, request) {
  selected = request ? { guid, request, until: Date.now() + startWindow } : null
}

export function approvalParams(guid, session = null) {
  const grant = session ? sessions.get(session) : selected
  if (!grant || grant.guid !== guid || grant.until < Date.now()) return {}
  return { access_request: grant.request }
}

export function bindApproval(guid, result, request, previous = null) {
  if (!request || !(result?.session_id || result?.status === 'ready')) return
  if (result.book_only) readers.set(guid, request)
  if (previous) sessions.delete(previous)
  if (selected?.request === request) selected = null
  if (result.session_id) {
    for (const [id, grant] of sessions) if (grant.until < Date.now()) sessions.delete(id)
    sessions.set(result.session_id, { guid, request, until: Date.now() + 86400000 })
  }
}

export function takeReadingApproval(guid) {
  const request = readers.get(guid)
  readers.delete(guid)
  return request
}

export function forgetApprovals() {
  selected = null
  sessions.clear()
  readers.clear()
}
