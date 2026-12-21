import { shallowRef, watch } from 'vue'
import { playbackScenePath, sceneCell } from 'src/utils/playbackScene'
import { getMyDevices } from './mediaComponentsService'
import { getMediaItem } from 'src/composables/useUnifiedMedia'
import { notificationArtwork } from 'src/composables/usePosterSource'
import {
  formatEpisodeTitle,
  getMediaImageUrl,
  getTmdbStillUrl,
} from 'src/composables/useMediaFormatters'
import { getConfiguredServerUrl } from 'src/utils/authStorage'
import { otherOnlineDevices } from 'src/utils/onlineDevices'

// A toolbar selection can enrich one session without replacing the others.
const kinds = new Set([
  'episode',
  'movie',
  'song',
  'music',
  'audio',
  'audiobook',
  'audiobook_chapter',
])
const selected = shallowRef(null)
export function selectAndroidRemote(data) {
  selected.value = data.device && data.guid && kinds.has(data.kind) ? data : null
}

const readItem = (guid) =>
  getMediaItem(guid, {
    load_files: false,
    load_releases: false,
    load_external_ids: false,
  })

async function artworkFor(item, kind, current) {
  const episode = kind === 'episode'
  const still = item.extra_data?.still_path || item.still_path || item.poster_path
  if (episode && still) {
    const image = await notificationArtwork(getTmdbStillUrl(still, 'w300'))
    if (image || !current()) return image
  }
  if (!episode) {
    const image = await notificationArtwork(getMediaImageUrl(item, { fallback: null }))
    if (image || !current()) return image
    if (item.backdrop_path && item.poster_path) {
      const poster = await notificationArtwork(
        getMediaImageUrl(item, { preferBackdrop: false, fallback: null }),
      )
      if (poster || !current()) return poster
    }
  }
  let parent = item.show_guid || item.parent_guid
  for (let i = 0; parent && i < (episode ? 2 : 1) && current(); i++) {
    const row = await readItem(parent)
    if (!row || !current()) return null
    parent = row.parent_guid
    if (episode && parent && row.media_type === 'SEASONS') continue
    const image = await notificationArtwork(getMediaImageUrl(row, { fallback: null }))
    if (image) return image
  }
  return null
}

export function watchAndroidRemote(auth, ws, localAudioActive) {
  const plugin = window.Capacitor?.Plugins?.StreamarrPlayer
  if (typeof plugin?.remoteMedia !== 'function') return () => {}
  let stamp = ''
  function publish(data) {
    const next = JSON.stringify(data)
    if (stamp === next) return
    stamp = next
    plugin.remoteMedia(data).catch(() => {
      if (stamp === next) stamp = ''
    })
  }
  const stop = watch(
    [
      () => auth.initialized && auth.isLoggedIn && auth.user?.guid,
      () => auth.deviceId,
      getConfiguredServerUrl,
      () => ws.isConnected.value,
      () => {
        const playback = ws.currentPlayback.value
        return (
          localAudioActive.value || Boolean(playback?.mediaGuid && playback.mediaType !== 'audio')
        )
      },
    ],
    ([owner, local, , online, busy], _, cleanup) => {
      if (!owner || !local || !online || busy) {
        if (!owner) selected.value = null
        publish(busy && owner ? { localPlayback: true } : {})
        return
      }
      let disposed = false,
        loading = false,
        resync = false
      const devices = new Map()
      const details = new Map()
      function enrich(data) {
        const { guid, kind, device } = data
        let info = details.get(device)
        if (info?.guid !== guid || info.kind !== kind) {
          info = { guid, kind }
          details.set(device, info)
          const currentItem = () => !disposed && details.get(device) === info
          readItem(guid)
            .then(async (item) => {
              if (!item || !currentItem()) return
              if (kind === 'episode' && item.show_title) {
                info.title = formatEpisodeTitle({
                  showTitle: item.show_title,
                  seasonNumber: item.season_number,
                  episodeNumber: item.episode_number,
                  episodeTitle: item.title || data.title,
                  fallback: item.show_title,
                })
                render()
              }
              const art = await artworkFor(item, kind, currentItem)
              if (art && currentItem() && !info.scene) {
                info.art = art
                render()
              }
            })
            .catch(() => {})
        }
        if (kind === 'movie' || kind === 'episode') {
          const cell = sceneCell(data.position)
          if (info.cell !== cell) {
            info.cell = cell
            const path = playbackScenePath(data.device, guid)
            notificationArtwork(path).then((image) => {
              if (!image || disposed || details.get(device) !== info || info.cell !== cell) return
              info.scene = true
              info.art = image
              render()
            })
          }
        }
        // The native session keeps the decoded bitmap until the item changes.
        const art = info.art
        delete info.art
        return { ...data, title: info.title || data.title, ...(art ? { art } : {}) }
      }
      function render() {
        if (disposed) return
        const sessions = new Map()
        for (const d of devices.values()) {
          if (!d.current_media_guid || !kinds.has(d.current_media_type)) continue
          sessions.set(d.device_id, {
            guid: d.current_media_guid,
            kind: d.current_media_type,
            owner,
            device: d.device_id,
            name: d.name || d.platform || d.browser || 'Streamarr',
            title: d.current_media_title || 'Streamarr',
            playing: d.is_playing,
            position: d.current_playback_position || 0,
            duration: d.current_playback_duration || 0,
            commands: d.device_info?.capabilities?.supported_commands || [],
          })
        }
        const manual = selected.value
        if (manual?.owner === owner && manual.device !== local) sessions.set(manual.device, manual)
        for (const id of details.keys()) if (!sessions.has(id)) details.delete(id)
        publish(sessions.size ? { sessions: [...sessions.values()].map(enrich) } : {})
      }
      async function sync() {
        if (loading || disposed) return
        loading = true
        try {
          const { items } = await getMyDevices({ page_size: 100 })
          if (disposed) return
          const seen = new Set()
          for (const device of otherOnlineDevices(items || [], local)) {
            if (device.user_id !== owner) continue
            seen.add(device.device_id)
            const old = devices.get(device.device_id)
            if (
              !old ||
              !(Date.parse(old.playback_updated_at) > Date.parse(device.playback_updated_at))
            )
              devices.set(device.device_id, device)
          }
          for (const id of devices.keys()) if (!seen.has(id)) devices.delete(id)
          render()
        } catch (error) {
          // A timeout isn't a stop signal. Keep the last authoritative
          // snapshot until a successful sync, logout or loss of permission.
          if (!disposed && [401, 403].includes(error?.response?.status)) {
            devices.clear()
            selected.value = null
            render()
          }
        } finally {
          loading = false
          if (resync) {
            resync = false
            void sync()
          }
        }
      }
      function update(event) {
        if (!event?.device_id || event.device_id === local) return
        const d = devices.get(event.device_id)
        if (!d) {
          if (event.media_guid && kinds.has(event.media_type)) {
            if (loading) resync = true
            else void sync()
          }
          return
        }
        if (Date.parse(event.updated_at) < Date.parse(d.playback_updated_at)) return
        Object.assign(d, {
          current_media_guid: event.media_guid,
          current_media_type: event.media_type,
          current_media_title: event.media_title,
          current_playback_position: event.position_seconds,
          current_playback_duration: event.duration_seconds,
          playback_updated_at: event.updated_at,
          is_playing: event.is_playing,
        })
        render()
      }
      const manual = watch(selected, render)
      ws.onGlobalEvent('device_playback', update)
      // A disconnected device can disappear without a final stop event.
      const timer = setInterval(() => {
        if (details.size) void sync()
      }, 30000)
      document.addEventListener('visibilitychange', sync)
      cleanup(() => {
        disposed = true
        manual()
        clearInterval(timer)
        document.removeEventListener('visibilitychange', sync)
        ws.offGlobalEvent('device_playback', update)
        publish({})
      })
      void sync()
    },
    { immediate: true },
  )
  return () => {
    stop()
    publish({})
  }
}
