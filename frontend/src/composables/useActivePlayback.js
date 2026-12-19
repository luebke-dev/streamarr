import { computed, ref, watch } from 'vue'
import { useWebSocket } from './useWebSocket'
import { getMyDevices } from 'src/services/mediaComponentsService'
import { activeCompanion, companionLifetime } from 'src/services/gameSessions'
import { playbackScenePath, sceneCell } from 'src/utils/playbackScene'
import { getStoredDeviceId } from 'src/utils/deviceIdentity'

// Devices report every five seconds. Expire silent players after three missed reports.
const TIMEOUT = 15000

export function useActivePlayback(owner, sessions) {
  const ws = useWebSocket()
  const playing = ref(new Map())
  // PiP belongs to the game session. It must not replace the device's primary player.
  const companions = ref(new Map())
  watch(
    [owner, sessions],
    ([user, rows], _, cleanup) => {
      companions.value.clear()
      if (!user) return
      const timers = []
      for (const { session_id, devices, context } of rows) {
        const media = activeCompanion(context)
        if (!devices || !media?.guid) continue
        companions.value.set(session_id, media.guid)
        timers.push(
          setTimeout(
            () => companions.value.delete(session_id),
            (companionLifetime - context.media_age_seconds) * 1000,
          ),
        )
      }
      cleanup(() => timers.forEach(clearTimeout))
    },
    { immediate: true },
  )

  watch(
    owner,
    (user, _, cleanup) => {
      playing.value.clear()
      if (!user) return
      const localId = getStoredDeviceId()
      const timers = new Map()
      const timestamps = new Map()
      let version = 0

      function update({ device_id: id, media_guid, is_playing, updated_at, position_seconds }) {
        if (!id || id === localId) return
        const time = Date.parse(updated_at) || Date.now()
        if (time < timestamps.get(id)) return
        timestamps.set(id, time)
        clearTimeout(timers.get(id))
        if (!is_playing || !media_guid) {
          playing.value.delete(id)
          return
        }
        playing.value.set(id, { guid: media_guid, position: position_seconds })
        timers.set(
          id,
          setTimeout(() => playing.value.delete(id), TIMEOUT),
        )
      }

      async function refresh() {
        if (document.hidden) return
        const request = ++version
        try {
          const { items } = await getMyDevices({ page_size: 100 })
          if (request !== version) return
          for (const device of items || []) {
            if (!device.is_ws_connected || !device.playback_updated_at) continue
            if (Date.now() - Date.parse(device.playback_updated_at) > TIMEOUT) continue
            update({
              device_id: device.device_id,
              media_guid: device.current_media_guid,
              position_seconds: device.current_playback_position,
              is_playing: device.is_playing,
              updated_at: device.playback_updated_at,
            })
          }
        } catch {
          // Device events and local playback still work without the initial snapshot.
        }
      }

      ws.onGlobalEvent('device_playback', update)
      ws.onReconnected(refresh)
      document.addEventListener('visibilitychange', refresh)
      refresh()
      cleanup(() => {
        version++
        timers.forEach(clearTimeout)
        ws.offGlobalEvent('device_playback', update)
        ws.offReconnected(refresh)
        document.removeEventListener('visibilitychange', refresh)
      })
    },
    { immediate: true },
  )

  const sources = computed(() => {
    const rows = new Map()
    for (const [id, media] of playing.value) rows.set(media.guid, { id, position: media.position })
    const local = ws.currentPlayback.value
    if (owner() && local.isPlaying && local.mediaGuid)
      rows.set(local.mediaGuid, { id: getStoredDeviceId(), position: local.position })
    for (const { session_id, context } of sessions.value) {
      const guid = companions.value.get(session_id)
      if (guid) rows.set(guid, { id: session_id, position: context.media.position, game: true })
    }
    return rows
  })
  const playingIds = computed(() => new Set(sources.value.keys()))
  function sceneFor(guid) {
    const source = sources.value.get(guid)
    if (!source?.id || !Number.isFinite(source.position) || source.position < 0) return null
    const path = playbackScenePath(source.id, guid, source.game)
    // Only the server determines the playback position. The cell just triggers refreshes.
    return { key: owner() + path, path: path + '?cell=' + sceneCell(source.position) }
  }
  return { playing: playingIds, companions, sceneFor }
}
