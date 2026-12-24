import { defineStore } from 'pinia'
import { ref, computed } from 'vue'
import { getMyDevices } from 'src/shared/devices/deviceApi'
import { api } from 'src/shared/api/client'
import { useAuthStore } from 'src/shared/session/auth'
import { logger } from 'src/shared/utils/logger'

export const useOfflineStore = defineStore('offline', () => {
  const currentDevice = ref(null)
  const manifest = ref(null)
  const deviceOfflineItems = ref({})
  const deviceManifests = ref({})
  const loading = ref(false)
  const error = ref(null)
  const requestErrorMessage = ref('')
  const objectUrls = ref({})
  const objectUrlRequests = new Map()

  const manifestItems = computed(() => manifest.value?.items || [])
  const statusOrder = ['queued', 'downloading', 'ready', 'failed', 'removed']

  function errorDetail(err) {
    const detail = err?.response?.data?.detail
    if (typeof detail === 'string') return detail
    if (Array.isArray(detail)) return detail.map((item) => item.msg || item.message).join(', ')
    return err?.message || 'Offline sync request failed'
  }

  function isExpired(item) {
    return item?.expires_at ? new Date(item.expires_at).getTime() <= Date.now() : false
  }

  function offlineStatusCounts(items = []) {
    const counts = Object.fromEntries(statusOrder.map((status) => [status, 0]))
    for (const item of items) {
      if (counts[item.status] == null) counts[item.status] = 0
      counts[item.status] += 1
    }
    return counts
  }

  let deviceOwner
  async function loadCurrentDevice({ force = false } = {}) {
    const authStore = useAuthStore()
    const owner = [authStore.user?.guid, authStore.deviceId].join('/')
    if (deviceOwner !== owner) {
      deviceOwner = owner
      currentDevice.value = manifest.value = null
      clearObjectUrls()
    }
    if (currentDevice.value && !force) return currentDevice.value
    try {
      const devices = await getMyDevices()
      if (deviceOwner !== owner || owner !== [authStore.user?.guid, authStore.deviceId].join('/'))
        return null
      currentDevice.value =
        devices.find((device) => device.device_id === authStore.deviceId) || null
      return currentDevice.value
    } catch (err) {
      error.value = err
      logger.warn('[Offline] Failed to load current device:', err)
      throw err
    }
  }

  async function fetchDeviceOfflineItems(deviceGuid, { force = false } = {}) {
    if (!deviceGuid) return { items: [], total: 0 }
    if (deviceOfflineItems.value[deviceGuid] && !force) {
      return deviceOfflineItems.value[deviceGuid]
    }

    try {
      const response = await api.get(`/api/devices/${deviceGuid}/offline-items`)
      const payload = response.data || { items: [], total: 0 }
      deviceOfflineItems.value = {
        ...deviceOfflineItems.value,
        [deviceGuid]: payload,
      }
      return payload
    } catch (err) {
      error.value = err
      logger.warn('[Offline] Failed to load device offline items:', err)
      throw err
    }
  }

  async function fetchManifest({ force = false, deviceGuid = null } = {}) {
    const device = deviceGuid ? null : await loadCurrentDevice({ force })
    const targetDeviceGuid = deviceGuid || device?.guid
    if (!targetDeviceGuid) {
      manifest.value = { items: [], total: 0 }
      return manifest.value
    }
    if (deviceGuid && deviceManifests.value[deviceGuid] && !force) {
      return deviceManifests.value[deviceGuid]
    }
    if (!deviceGuid && manifest.value && !force) return manifest.value

    loading.value = true
    error.value = null
    try {
      const response = await api.get(`/api/devices/${targetDeviceGuid}/offline-items/manifest`)
      const payload = response.data || { items: [], total: 0 }
      deviceManifests.value = {
        ...deviceManifests.value,
        [targetDeviceGuid]: payload,
      }
      if (!deviceGuid || currentDevice.value?.guid === targetDeviceGuid) {
        manifest.value = payload
      }
      return payload
    } catch (err) {
      error.value = err
      logger.warn('[Offline] Failed to load offline manifest:', err)
      throw err
    } finally {
      loading.value = false
    }
  }

  function findManifestItem(mediaGuid, { forDownload = false } = {}) {
    return manifestItems.value.find(
      (item) =>
        item.media_guid === mediaGuid &&
        (item.status === 'ready' ||
          (forDownload && ['queued', 'downloading'].includes(item.status))) &&
        item.download_url &&
        !isExpired(item),
    )
  }

  async function createObjectUrlForMedia(mediaGuid, { force = false } = {}) {
    if (!mediaGuid) return null
    if (objectUrls.value[mediaGuid] && !force) return objectUrls.value[mediaGuid]
    if (objectUrlRequests.has(mediaGuid) && !force) return objectUrlRequests.get(mediaGuid)

    const request = (async () => {
      const wasCached = Boolean(manifest.value)
      await fetchManifest({ force })
      let item = findManifestItem(mediaGuid)
      // The cached manifest's signed download URLs may have expired; retry once
      // with a forced refetch before giving up so still-valid URLs are used.
      if (!item && !force && wasCached) {
        await fetchManifest({ force: true })
        item = findManifestItem(mediaGuid)
      }
      if (!item) return null

      const response = await api.get(item.download_url, { responseType: 'blob' })
      const url = URL.createObjectURL(response.data)
      if (objectUrls.value[mediaGuid]) releaseObjectUrl(mediaGuid)
      objectUrls.value = {
        ...objectUrls.value,
        [mediaGuid]: { url, item },
      }
      return objectUrls.value[mediaGuid]
    })().finally(() => {
      if (objectUrlRequests.get(mediaGuid) === request) {
        objectUrlRequests.delete(mediaGuid)
      }
    })

    objectUrlRequests.set(mediaGuid, request)
    return request
  }

  function releaseObjectUrl(mediaGuid, expectedUrl) {
    const entry = objectUrls.value[mediaGuid]
    if (expectedUrl && entry?.url !== expectedUrl) return
    if (entry?.url) URL.revokeObjectURL(entry.url)
    const next = { ...objectUrls.value }
    delete next[mediaGuid]
    objectUrls.value = next
  }

  /**
   * Reports what became of one item on this device.
   *
   * The server owns the offline state machine (`queued → downloading → ready`); a client that
   * downloads without reporting leaves the user looking at "queued" in every other client.
   * Fields are sent as the schema expects them (`downloaded_bytes`, not `bytes`).
   */
  async function updateOfflineItem(
    mediaGuid,
    { deviceGuid = null, status, progress = null, downloadedBytes = null, totalBytes = null } = {},
  ) {
    const device = deviceGuid ? null : await loadCurrentDevice()
    const targetDeviceGuid = deviceGuid || device?.guid
    if (!targetDeviceGuid) throw new Error('No device is available for offline sync')

    const body = { media_guid: mediaGuid, status }
    if (progress != null) body.progress = Math.max(0, Math.min(100, progress))
    if (downloadedBytes != null) body.downloaded_bytes = downloadedBytes
    if (totalBytes != null && totalBytes > 0) body.total_bytes = totalBytes

    const response = await api.post(`/api/devices/${targetDeviceGuid}/offline-items`, body)
    const payload = response.data || { items: [], total: 0 }
    deviceOfflineItems.value = {
      ...deviceOfflineItems.value,
      [targetDeviceGuid]: payload,
    }
    // The manifest carries the signed URL and the status the interface renders; it is stale the
    // moment we report something, so it is dropped instead of patched by hand.
    manifest.value = null
    const nextManifests = { ...deviceManifests.value }
    delete nextManifests[targetDeviceGuid]
    deviceManifests.value = nextManifests
    return payload
  }

  async function requestOfflineSync(mediaGuids, { deviceGuid = null, expiresAt = null } = {}) {
    requestErrorMessage.value = ''
    try {
      const device = deviceGuid ? null : await loadCurrentDevice()
      const targetDeviceGuid = deviceGuid || device?.guid
      if (!targetDeviceGuid) throw new Error('No device is available for offline sync')
      const response = await api.post(
        `/api/devices/${targetDeviceGuid}/offline-items/sync-request`,
        {
          media_guids: Array.isArray(mediaGuids) ? mediaGuids : [mediaGuids],
          ...(expiresAt ? { expires_at: expiresAt } : {}),
        },
      )
      const payload = response.data || { items: [], total: 0 }
      deviceOfflineItems.value = {
        ...deviceOfflineItems.value,
        [targetDeviceGuid]: payload,
      }
      manifest.value = null
      const nextManifests = { ...deviceManifests.value }
      delete nextManifests[targetDeviceGuid]
      deviceManifests.value = nextManifests
      return payload
    } catch (err) {
      requestErrorMessage.value = errorDetail(err)
      logger.warn('[Offline] Offline sync request failed:', err)
      throw err
    }
  }

  function clearObjectUrls() {
    for (const entry of Object.values(objectUrls.value)) {
      if (entry?.url) URL.revokeObjectURL(entry.url)
    }
    objectUrls.value = {}
  }

  function resetManifest() {
    manifest.value = null
    error.value = null
  }

  return {
    currentDevice,
    manifest,
    manifestItems,
    deviceOfflineItems,
    deviceManifests,
    objectUrls,
    loading,
    error,
    requestErrorMessage,
    statusOrder,
    offlineStatusCounts,
    loadCurrentDevice,
    fetchDeviceOfflineItems,
    fetchManifest,
    findManifestItem,
    createObjectUrlForMedia,
    requestOfflineSync,
    updateOfflineItem,
    releaseObjectUrl,
    clearObjectUrls,
    resetManifest,
  }
})
