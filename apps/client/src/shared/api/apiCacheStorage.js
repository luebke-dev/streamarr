import { logger } from 'src/shared/utils/logger'
import { clearApiCacheStorage } from 'src/shared/utils/storageQuota'

// Persistent layer of useApiResponseCache. A failed or blocked IndexedDB
// connection must never block the library or evict credentials/preferences.
const RESPONSE_BUDGET = 32 * 1024 * 1024
const MAX_BYTES = 2 * 1024 * 1024
let opening

function database() {
  if (!opening) {
    opening = new Promise((resolve) => {
      clearApiCacheStorage() // Drop v3 localStorage entries once, no dual writes.
      if (typeof indexedDB === 'undefined') return resolve(null)
      const request = indexedDB.open('streamarr-api-cache', 2)
      request.onupgradeneeded = () => {
        const db = request.result
        // v1 responses are disposable. The catalogue has its own lifecycle.
        if (db.objectStoreNames.contains('responses')) db.deleteObjectStore('responses')
        db.createObjectStore('responses')
        db.createObjectStore('sizes').createIndex('writtenAt', 'writtenAt')
        db.createObjectStore('catalog')
        db.createObjectStore('covers')
      }
      request.onblocked = request.onerror = () => resolve(null)
      request.onsuccess = () => {
        const db = request.result
        db.onversionchange = () => {
          db.close()
          opening = null
        }
        resolve(db)
      }
    })
  }
  return opening
}

async function transaction(mode, run, stores = ['responses'], strict = false) {
  try {
    const db = await database()
    if (!db) {
      if (strict) throw new Error('Storage unavailable')
      return
    }
    return await new Promise((resolve, reject) => {
      const tx = db.transaction(stores, mode)
      tx.onabort = () => reject(tx.error)
      const request = run(tx.objectStore(stores[0]), tx)
      tx.oncomplete = () => resolve(request?.result)
    })
  } catch (error) {
    if (strict) throw error
    logger.debug('Persistent API cache unavailable', error)
  }
}

export function readPersistentEntry(key) {
  return transaction('readonly', (store) => store.get(key))
}

export function writePersistentEntry(key, entry) {
  return transaction(
    'readwrite',
    (store, tx) => {
      const sizes = tx.objectStore('sizes')
      const bytes = new Blob([JSON.stringify(entry), key]).size
      if (bytes > MAX_BYTES) {
        store.delete(key)
        sizes.delete(key)
        return
      }
      const writtenAt = Date.now()
      store.put({ ...entry, writtenAt }, key)
      sizes.put({ key, writtenAt, bytes }, key)
      const rows = sizes.index('writtenAt').getAll()
      rows.onsuccess = () => {
        let total = rows.result.reduce((sum, row) => sum + row.bytes, 0)
        for (const row of rows.result) {
          if (total <= RESPONSE_BUDGET) break
          if (row.key === key) continue
          store.delete(row.key)
          sizes.delete(row.key)
          total -= row.bytes
        }
      }
    },
    ['responses', 'sizes'],
  )
}

export function invalidatePersistentEntries(matches) {
  if (!matches) {
    const stores = ['responses', 'sizes', 'catalog', 'covers']
    return transaction(
      'readwrite',
      (_, tx) => {
        for (const name of stores) tx.objectStore(name).clear()
      },
      stores,
    )
  }
  return transaction(
    'readwrite',
    (store, tx) => {
      const sizes = tx.objectStore('sizes')
      const keys = store.getAllKeys()
      keys.onsuccess = () => {
        for (const key of keys.result)
          if (matches(key)) {
            store.delete(key)
            sizes.delete(key)
          }
      }
    },
    ['responses', 'sizes'],
  )
}

export function catalogEntry(scope, guid) {
  return transaction('readonly', (store) => store.get([scope, guid]), ['catalog'])
}

// Keys sort by UUID just like the server cursor. Replace each complete range
// atomically, removing vanished titles without clearing untouched pages on error.
export function saveCatalogPage(scope, prefix, items, version, current) {
  return transaction(
    'readwrite',
    (store) => {
      if (!current()) return
      store.delete(IDBKeyRange.bound([scope, prefix], [scope, prefix + '~']))
      for (const item of items) store.put(item, [scope, item.guid])
      store.put(version, [scope, prefix])
    },
    ['catalog'],
    true,
  )
}

export function offlineCover(key) {
  return transaction('readonly', (store) => store.get(key), ['covers'])
}

export function saveOfflineCover(key, blob, current) {
  return transaction(
    'readwrite',
    (store) => {
      if (current()) return blob ? store.put(blob, key) : store.delete(key)
    },
    ['covers'],
  )
}
