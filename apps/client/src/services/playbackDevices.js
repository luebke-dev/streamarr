import { getMyDevices } from './mediaComponentsService'
import { otherOnlineDevices } from 'src/utils/onlineDevices'
import { getConfiguredServerUrl } from 'src/utils/authStorage'

// The home row and Android controls follow the same private device feed. A Link
// handover can interrupt the socket while authenticated HTTP still works.
const feeds = new Map()

export function watchPlaybackDevices(ws, owner, local, listener) {
  const key = JSON.stringify([getConfiguredServerUrl(), owner, local])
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
  const feed = { listeners, loading: false, sync, stop }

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
      for (const listener of listeners) listener.snapshot(rows)
    } catch (error) {
      retry = true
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
  ws.onReconnected(resume)
  document.addEventListener('visibilitychange', resume)
  window.addEventListener('online', resume)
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
    document.removeEventListener('visibilitychange', resume)
    window.removeEventListener('online', resume)
    ws.offGlobalEvent('device_playback', update)
    ws.offReconnected(resume)
  }
  return feed
}
