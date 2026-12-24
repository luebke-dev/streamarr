import { api } from 'src/shared/api/client'
import { cachedApiGet } from 'src/shared/api/cachedRequests'
import { invalidateApiCache } from 'src/shared/api/responseCache'
import { metadataPolicy } from 'src/features/library/mediaApi'

export async function getPerson(guid, { autoImport = true } = {}) {
  const config = autoImport ? {} : { params: { auto_import: false } }
  const response = await cachedApiGet(`/api/persons/${guid}`, config, metadataPolicy)
  return response.data
}

export async function getPersonCredits(guid) {
  const response = await cachedApiGet(`/api/persons/${guid}/credits`, {}, metadataPolicy)
  return response.data
}

// The profile and its credits share one cache prefix. Refresh both on import.
export function invalidatePerson(guid) {
  return invalidateApiCache(`/api/persons/${guid}`)
}

export async function importPersonFilmography(guid) {
  const response = await api.post(`/api/persons/${guid}/import-filmography?force=true`)
  await invalidatePerson(guid)
  return response.data
}
