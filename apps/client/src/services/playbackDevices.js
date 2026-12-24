import { getMyDevices } from './mediaComponentsService'
import { otherOnlineDevices, watchDeviceRecovery } from 'src/shared/devices/onlineDevices'
import { getConfiguredServerUrl } from 'src/platform/authStorage'

// The home row, remote picker and Android controls share one private feed. A Link
// handover can interrupt the socket while authenticated HTTP still works.
const feeds = new Map()

function feedKey(owner, local) {
  return JSON.stringify([getConfiguredServerUrl(), owner, local])
}

export function refreshPlaybackDevices(owner, local) {
  const feed = feeds.get(feedKey(owner, local))
  if (feed && !feed.loading && (!feed.lastRead || Date.now() - feed.lastRead >= 5000))
    void feed.sync()
}

export function applyPlaybackEvent(device, event) {
  if (Date.parse(event.updated_at) < Date.parse(device.playback_updated_at)) return false
  Object.assign(device, {
    current_media_guid: event.media_guid,
    current_media_type: event.media_type,
    current_media_title: event.media_title,
    current_playback_position: event.position_seconds,
    current_playback_duration: event.duration_seconds,
    playback_updated_at: event.updated_at,
    is_playing: event.is_playing,
  })
  return true
}

export function watchPlaybackDevices(ws, owner, local, listener) {
  const key = feedKey(owner, local)
  let feed = feeds.get(key)
  if (!feed) {
    feed = deviceFeed(ws, owner, local)
    feeds.set(key, feed)
  }
  feed.listeners.add(listener)
  if (!feed.loading) void feed.sync()
  return () => {
    if (!feed.listeners.delete(listener) || feed.listeners.size) return
    feed.stop()
    feeds.delete(key)
  }
}

function deviceFeed(ws, owner, local) {
  const listeners = new Set()
  let retry = false
  let pending = false
  const feed = { listeners, loading: false, lastRead: 0, sync, stop }

  async function sync() {
    if (!listeners.size || document.hidden) return
    if (feed.loading) {
      pending = true
      return
    }
    feed.loading = true
    try {
      // Let the page start its initial history request before device discovery.
      await Promise.resolve()
      if (!listeners.size) return
      const { items } = await getMyDevices({ page_size: 100 })
      const rows = otherOnlineDevices(items || [], local).filter((d) => d.user_id === owner)
      retry = false
      feed.lastRead = Date.now()
      for (const listener of listeners) listener.snapshot(rows)
    } catch (error) {
      retry = true
      feed.lastRead = 0
      for (const listener of listeners) listener.error?.()
      if ([401, 403].includes(error?.response?.status)) {
        for (const listener of listeners) listener.revoked()
      }
    } finally {
      feed.loading = false
      if (pending) {
        pending = false
        void sync()
      }
    }
  }

  function update(event) {
    if (!event?.device_id || event.device_id === local) return
    for (const listener of listeners) listener.update(event, sync)
  }

  function resume() {
    if (document.hidden) return
    for (const listener of listeners) listener.resume?.()
    void sync()
  }

  ws.onGlobalEvent('device_playback', update)
  const stopRecovery = watchDeviceRecovery(ws, resume)
  let ticks = 0
  const timer = setInterval(() => {
    if (document.hidden || feed.loading) return
    if (
      retry ||
      ws.isConnected?.value === false ||
      (++ticks % 3 === 0 && [...listeners].some((listener) => listener.needsSync?.()))
    )
      void sync()
  }, 10000)

  function stop() {
    clearInterval(timer)
    stopRecovery()
    ws.offGlobalEvent('device_playback', update)
  }
  return feed
}
