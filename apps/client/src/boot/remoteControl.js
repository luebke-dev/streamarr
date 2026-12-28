/**
 * Remote Control Boot File
 *
 * Handles incoming remote control commands globally.
 * When a play command is received from another device,
 * it navigates to the PlayPage to start playback.
 */

import { useAudioPlayerStore } from 'src/features/music/audioPlayer'
import { receivePlayback } from 'src/features/remote-control/mediaHandoff'
import {
  syncMusic,
  controlMusic,
  musicQueueIds,
  playMusicQueue,
} from 'src/features/music/musicConnect'
import { Notify } from 'quasar'
import { forgetApprovals } from 'src/features/playback/approval'
import { timeNotice } from 'src/shared/utils/libraryAccess'
import { watch } from 'vue'
import { boot } from 'quasar/wrappers'
import { useWebSocket } from 'src/shared/api/useWebSocket'
import { useAuthStore } from 'src/shared/session/auth'
import { usePartyStore } from 'src/features/parties/party'
import { useRemoteControlStore } from 'src/features/remote-control/remoteControl'
import { logger } from 'src/shared/utils/logger'
import { nativeNotice } from 'src/platform/notifications'
import { watchNativeInbox } from 'src/features/notifications/nativeNotifications'
import { watchAndroidRemote } from 'src/features/remote-control/androidRemoteMedia'
import { watchAndroidAudio } from 'src/features/music/androidAudio'
import { watchAndroidGames, watchDesktopGames } from 'src/features/gaming/sessions/gameSessions'
import { watchControllerLinks } from 'src/features/gaming/couch-play/couchController'
import { isNativePlatform } from 'src/platform/authStorage'
import { isAndroidApp, isDesktopApp } from 'src/platform/runtime'
import { gameResolutionValues } from 'src/shared/devices/gameCapabilities'
import {
  registerDeviceCapabilities,
  resetDeviceCapabilityRegistration,
} from 'src/shared/devices/registerDevice'

import { revealDesktop as showDesktop } from 'src/platform/desktop/shell'

let unsubscribe = null

async function revealDesktop() {
  if (!isDesktopApp()) return true
  try {
    await showDesktop()
    return true
  } catch (error) {
    logger.warn('[RemoteControl] Could not reveal desktop window:', error)
    return false
  }
}

export default boot(({ router, app }) => {
  // Clean up any previous handler (hot reload safety)
  if (unsubscribe) {
    unsubscribe()
    unsubscribe = null
  }

  if (isNativePlatform()) {
    const stopLinks = watchControllerLinks(router, (key) =>
      Notify.create({
        message: app.config.globalProperties.$t('party.couch.' + key),
        icon: 'mdi-cellphone-link-off',
        position: 'top',
      }),
    )
    if (import.meta.hot) import.meta.hot.dispose(stopLinks)
  }
  const ws = useWebSocket()
  const authStore = useAuthStore()
  if (isDesktopApp() || isAndroidApp()) {
    const stopInbox = watchNativeInbox(authStore, ws)
    if (import.meta.hot) import.meta.hot.dispose(stopInbox)
  }
  if (isDesktopApp()) {
    const stop = watchDesktopGames(router, authStore, revealDesktop, app.config.globalProperties.$t)
    if (import.meta.hot) import.meta.hot.dispose(stop)
  }
  const remoteControlStore = useRemoteControlStore()
  const audio = useAudioPlayerStore()
  if (isAndroidApp()) {
    const stopGames = watchAndroidGames(router, authStore, app.config.globalProperties.$t)
    const localAudio = watchAndroidAudio(authStore, audio)
    const stopRemote = watchAndroidRemote(authStore, ws, localAudio.active)
    if (import.meta.hot)
      import.meta.hot.dispose(() => {
        localAudio.stop()
        stopGames()
        stopRemote()
      })
  }
  const stopMusicSync = syncMusic(audio, ws, router.currentRoute, authStore)
  if (import.meta.hot) import.meta.hot.dispose(stopMusicSync)

  async function handleCommand(data) {
    const { command, payload, from_device_id, from_user_id } = data

    const adminControl =
      data.admin_control === true && ['pause', 'resume', 'message', 'stop'].includes(command)
    if (!authStore.user?.guid || (!adminControl && from_user_id !== authStore.user.guid)) {
      logger.warn('[RemoteControl Boot] Ignoring command from different user')
      return
    }

    if (command === 'message') {
      if (payload?.text && (isDesktopApp() || isAndroidApp())) {
        try {
          await nativeNotice('Streamarr', payload.text)
          return
        } catch {
          logger.warn('System notification unavailable')
        }
      }
      if (payload?.text)
        Notify.create({
          message: payload.text,
          html: false,
          position: 'top',
          timeout: 8000,
          icon: 'mdi-message-text',
        })
      return
    }
    logger.debug('[RemoteControl Boot] Command received:', command)

    if (!payload) return
    const route = router.currentRoute?.value
    const playerOpen = /^\/(offline\/)?play\//.test(route?.path || '')
    if (command === 'receive_playback' || command === 'play_game') {
      const current = () =>
        route === router.currentRoute?.value &&
        authStore.user?.guid === from_user_id &&
        !usePartyStore().isInParty
      if (!payload.media_guid || !current() || route?.path?.startsWith('/offline/')) return
      if (command === 'receive_playback') {
        if (!playerOpen && payload.source_device_id && (await revealDesktop()) && current())
          await receivePlayback({ device_id: payload.source_device_id }, router, payload.media_guid)
        return
      }
      const options = gameResolutionValues({ desktop: isDesktopApp(), android: isAndroidApp() })
      if (!options.includes(payload.resolution ?? 'auto')) return
      if (!(await revealDesktop()) || !current()) return
      await remoteControlStore.openRemoteGame(router, payload, playerOpen, current)
      return
    }
    const queue = musicQueueIds(command, payload)
    if (queue) {
      // Only an explicit confirmation for the still-open video can leave
      // its player. A stale command must never interrupt a game or a party.
      const owner = authStore.user.guid
      const replacement = payload.replace_media_id
      if (
        playerOpen &&
        (!replacement ||
          route.params?.id !== replacement ||
          !route.path.startsWith('/play/') ||
          !['movie', 'episode', 'video'].includes(route.query?.type || 'movie') ||
          payload.play_command !== 'play_now')
      )
        return
      if (!playerOpen && replacement) return
      try {
        await playMusicQueue(
          audio,
          queue,
          payload.start_index ?? 0,
          payload.start_position_seconds,
          async () => {
            if (owner !== authStore.user?.guid || router.currentRoute?.value !== route) return false
            if (!playerOpen) return true
            if (usePartyStore().isInParty) return false
            const failure = await router.replace({ path: `/media/${replacement}` })
            return !failure && owner === authStore.user?.guid
          },
          payload.play_command,
          payload.music,
        )
      } catch (error) {
        logger.warn('[RemoteControl] Music queue unavailable', error)
      }
      return
    }
    if (!playerOpen) {
      if (controlMusic(audio, command, payload)) return
    }
    // The player-specific receiver only exists on PlayPage. Remote starts must
    // also work while the desktop is showing its library or settings.
    if (command === 'play' || command === 'play_media') {
      if (typeof payload.media_guid !== 'string' || !payload.media_guid) return
      if (command === 'play_media' && router.currentRoute?.value?.path?.startsWith('/play/')) return
      remoteControlStore.isRemoteControlled = true
      remoteControlStore.remoteController = from_device_id
      if (!(await revealDesktop())) return
      router.push({
        path: `/play/${payload.media_guid}`,
        query: { type: payload.media_type || 'movie' },
      })
    } else if (command === 'play_command') {
      if (router.currentRoute?.value?.path?.startsWith('/play/')) return
      const items = Array.isArray(payload.item_ids) ? payload.item_ids : []
      const index =
        Number.isInteger(payload.start_index) && payload.start_index >= 0 ? payload.start_index : 0
      const mediaId = items[index] || items[0]
      if (typeof mediaId !== 'string' || !mediaId) return
      const query = { play_command: payload.play_command || 'play_now' }
      if (payload.media_source_id) query.media_source_id = payload.media_source_id
      if (payload.start_position_seconds !== undefined)
        query.t = String(payload.start_position_seconds)
      if (payload.audio_stream_index !== undefined)
        query.audio_stream_index = String(payload.audio_stream_index)
      if (payload.subtitle_stream_index !== undefined)
        query.subtitle_stream_index = String(payload.subtitle_stream_index)
      remoteControlStore.isRemoteControlled = true
      remoteControlStore.remoteController = from_device_id
      if (!(await revealDesktop())) return
      router.push({ path: `/play/${mediaId}`, query })
    }
  }

  // Logout clears all socket subscribers. A subsequent login creates a new
  // session without re-running Quasar boot files, including on a cold launch.
  unsubscribe = watch(
    () => authStore.isAuthenticated,
    (authenticated, _, onCleanup) => {
      if (!authenticated) return
      void registerDeviceCapabilities({ includeWeb: true })
      onCleanup(resetDeviceCapabilityRegistration)
      onCleanup(forgetApprovals)
      const off = ws.on('remote_control', handleCommand)
      onCleanup(off)
      onCleanup(
        ws.on('library_time', (event) => {
          const { $t, $i18n } = app.config.globalProperties
          const message = timeNotice(event, $t, $i18n?.locale)
          if (message)
            Notify.create({
              message,
              icon: 'mdi-timer-outline',
              position: 'top',
              timeout: 8000,
              group: 'limit-' + event.library,
            })
        }),
      )
    },
    { immediate: true },
  )
  if (import.meta.hot) import.meta.hot.dispose(unsubscribe)
})
