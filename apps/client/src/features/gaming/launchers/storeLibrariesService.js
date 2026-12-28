import { api } from 'src/shared/api/client'

const base = '/api/coordinator/store-libraries'
const library = (store) => base + '/' + encodeURIComponent(store)

export async function storeLibraries(owner) {
  return (await api.get(owner ? base + '/shared/' + encodeURIComponent(owner) : base)).data
}

export async function refreshLibrary(store, steam) {
  const request = store === 'steam' ? steam : {}
  return (await api.post(library(store) + '/refresh', request, { timeout: 22000 })).data.status
}

export async function collectLibrary(store) {
  return (await api.post(library(store) + '/collect')).data.status
}

export async function shareLibrary(row, share) {
  await api.put(library(row.store) + '/sharing', {
    share_with_admin: share,
    ...(share && { revision: row.revision }),
  })
}

export async function disconnectLibrary(store) {
  await api.delete(library(store))
}
