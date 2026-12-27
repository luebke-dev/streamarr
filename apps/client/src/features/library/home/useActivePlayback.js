import { computed, ref, watch } from 'vue'
import { useWebSocket } from 'src/shared/api/useWebSocket'
import { watchPlaybackDevices } from 'src/features/remote-control/playbackDevices'
import { activeCompanion, companionLifetime } from 'src/features/gaming/sessions/gameSessions'
import { playbackScenePath, sceneCell } from 'src/features/remote-control/playbackScene'
import { getStoredDeviceId } from 'src/shared/session/deviceIdentity'

// Devices report every five seconds. Expire silent players after three missed reports.
const TIMEOUT = 15000

export function useActivePlayback(owner, sessions, resume) {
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
      const names = new Map()

      function update({
        device_id: id,
        device_name,
        media_guid,
        media_type,
        is_playing,
        updated_at,
        position_seconds,
      }) {
        if (!id || id === localId) return
        const time = Date.parse(updated_at) || Date.now()
        if (time < timestamps.get(id)) return
        timestamps.set(id, time)
        clearTimeout(timers.get(id))
        if (!is_playing || !media_guid) {
          playing.value.delete(id)
          return
        }
        playing.value.set(id, {
          guid: media_guid,
          kind: media_type,
          position: position_seconds,
          name: device_name || names.get(id),
          device_id: id,
        })
        timers.set(
          id,
          setTimeout(() => playing.value.delete(id), TIMEOUT),
        )
      }

      function reset() {
        timers.forEach(clearTimeout)
        timers.clear()
        timestamps.clear()
        names.clear()
        playing.value.clear()
      }
      const unsubscribe = watchPlaybackDevices(ws, user, localId, {
        resume,
        update,
        revoked: reset,
        snapshot(items) {
          for (const device of items) {
            names.set(device.device_id, device.name || device.browser || device.platform)
            const time = Date.parse(device.playback_updated_at)
            if (!Number.isFinite(time) || Date.now() - time > TIMEOUT) continue
            update({
              device_id: device.device_id,
              media_guid: device.current_media_guid,
              media_type: device.current_media_type,
              position_seconds: device.current_playback_position,
              is_playing: device.is_playing,
              updated_at: device.playback_updated_at,
            })
          }
        },
      })
      cleanup(() => {
        unsubscribe()
        reset()
      })
    },
    { immediate: true },
  )

  const sources = computed(() => {
    const rows = new Map()
    function add(source) {
      if (!rows.has(source.guid)) rows.set(source.guid, [])
      rows.get(source.guid).push(source)
    }
    // A linked preview belongs to the game. Keep other devices playing the same
    // item available for explicit selection instead of silently picking one.
    for (const { session_id, title, context } of sessions.value) {
      const guid = companions.value.get(session_id)
      if (guid)
        add({
          ...context.media,
          guid,
          game_session_id: session_id,
          name: title,
        })
    }
    const local = ws.currentPlayback.value
    if (owner() && local.isPlaying && local.mediaGuid)
      add({
        guid: local.mediaGuid,
        device_id: getStoredDeviceId(),
        position: local.position,
        kind: local.mediaType,
        local: true,
      })
    for (const media of playing.value.values()) add(media)
    return rows
  })
  const playingIds = computed(() => new Set(sources.value.keys()))
  function sceneFor(guid) {
    const source = sources.value.get(guid)?.[0]
    const id = source?.game_session_id || source?.device_id
    if (!id || !Number.isFinite(source.position) || source.position < 0) return null
    const path = playbackScenePath(id, guid, Boolean(source.game_session_id))
    // Only the server determines the playback position. The cell just triggers refreshes.
    return { key: owner() + path, path: path + '?cell=' + sceneCell(source.position) }
  }
  return { playing: playingIds, sources, companions, sceneFor }
}
