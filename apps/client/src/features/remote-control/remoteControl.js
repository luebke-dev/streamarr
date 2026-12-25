import { defineStore } from 'pinia'
import { ref, computed, nextTick } from 'vue'
import { useAuthStore } from 'src/shared/session/auth'
import { logger } from 'src/shared/utils/logger'
import { api } from 'src/shared/api/client'

export const useRemoteControlStore = defineStore('remoteControl', createRemoteControl)

// Game overlays can own a selection without changing the app-wide cast target.
export function createRemoteControl() {
  let sessionVersion = 0
  let latestPlayback = null
  // State
  const targetDevice = ref(null)
  const targetSession = ref(null)
  const targetSessionLoading = ref(false)
  const targetSessionError = ref(null)
  const targetCastStatus = ref(null)
  const targetCastStatusLoading = ref(false)
  const targetCastStatusError = ref(null)
  const isRemoteControlled = ref(false)
  const remoteController = ref(null)

  // Stores
  const authStore = useAuthStore()

  // Only a live, same-account command can skip the local game picker. Never
  // persist this in the URL or let a refresh repeat a previous launch.
  let gameSwitchGuard
  let switchingGame = false
  let pendingGame = null
  function registerGameSwitch(guard) {
    gameSwitchGuard = guard
    return () => {
      if (gameSwitchGuard === guard) gameSwitchGuard = undefined
    }
  }
  async function openRemoteGame(router, payload, playerOpen, current) {
    if (switchingGame || !current()) return
    const guard = gameSwitchGuard
    if (playerOpen && !guard) return
    switchingGame = true
    try {
      if (guard && !(await guard(payload.replace_media_id, current))) return
      if (!current() || guard !== gameSwitchGuard) return
      const query = { type: 'game' }
      if (payload.session_id) Object.assign(query, { session: payload.session_id, mode: 'join' })
      const target = { path: '/play/' + encodeURIComponent(payload.media_guid), query }
      pendingGame = {
        id: payload.media_guid,
        owner: authStore.user.guid,
        resolution: payload.resolution ?? 'auto',
      }
      if (playerOpen) await router.replace(target)
      else await router.push(target)
      await nextTick()
    } finally {
      pendingGame = null
      switchingGame = false
    }
  }
  function takeRemoteGame(id) {
    const launch = pendingGame
    pendingGame = null
    return launch?.id === id && launch.owner === authStore.user?.guid ? launch : null
  }

  // Computed
  const isControllingRemote = computed(() => targetDevice.value !== null)
  const hasRemoteTarget = computed(() => !!targetDevice.value)
  const targetCapabilities = computed(() => targetSession.value?.capabilities || null)
  const targetNowPlaying = computed(() => targetSession.value?.now_playing || null)
  const targetQueueState = computed(() => targetSession.value?.queue_state || null)
  const supportedCommands = computed(() => {
    const device = targetDevice.value
    if (!device) return []
    if (isNativeCastTarget(device)) {
      if (Array.isArray(device.supported_commands)) return device.supported_commands
      if (device.protocol === 'chromecast') {
        return ['play', 'pause', 'resume', 'stop', 'seek', 'play_queue', 'volume', 'mute']
      }
      if (device.protocol === 'dlna') return ['play', 'pause', 'resume', 'stop', 'seek']
      if (device.protocol === 'airplay') return ['play', 'pause', 'resume', 'stop']
      return []
    }
    return Array.isArray(targetCapabilities.value?.supported_commands)
      ? targetCapabilities.value.supported_commands
      : []
  })
  const supportsVolumeControl = computed(() => {
    const device = targetDevice.value
    if (!device) return false
    if (isNativeCastTarget(device)) {
      return Boolean(device.supports_volume_control || device.protocol === 'chromecast')
    }
    return Boolean(targetCapabilities.value?.supports_volume_control)
  })
  const supportsQueueControl = computed(() => {
    const device = targetDevice.value
    if (!device) return false
    if (isNativeCastTarget(device)) {
      return supportedCommands.value.some((command) =>
        ['play_queue', 'queue_load', 'queue', 'next', 'previous'].includes(command),
      )
    }
    return Boolean(targetCapabilities.value?.supports_play_queue)
  })
  const supportsDisplayMessage = computed(
    () =>
      Boolean(targetCapabilities.value?.supports_display_message) && isCommandSupported('message'),
  )

  // Set target device for remote control
  function setTargetDevice(device) {
    sessionVersion++
    latestPlayback = null
    targetSessionLoading.value = false
    targetCastStatusLoading.value = false
    targetDevice.value = device
    targetSession.value = null
    targetSessionError.value = null
    targetCastStatus.value = null
    targetCastStatusError.value = null
    logger.debug('[RemoteControl] Target device:', device?.name || device?.browser || 'local')
  }

  function clearTargetDevice() {
    setTargetDevice(null)
  }

  // Send remote command to target device
  function isNativeCastTarget(target) {
    return !!target?.protocol && target.protocol !== 'streamarr'
  }

  function playbackProfileForTarget(target) {
    if (!target) return null
    if (target.playback_profile || target.profile_id) {
      return target.playback_profile || target.profile_id
    }
    if (target.protocol === 'chromecast') return 'chromecast'
    if (target.protocol === 'dlna') return 'dlna_generic'
    if (target.protocol === 'airplay') return 'browser'
    return null
  }

  function playbackOptionsForTarget(target = targetDevice.value) {
    if (!target) return {}
    const options = {}
    const profileId = playbackProfileForTarget(target)
    if (profileId) {
      options.profile_id = profileId
    }
    if (!isNativeCastTarget(target) && target.guid) {
      options.device_guid = target.guid
    }
    return options
  }

  async function sendCastTargetCommand(command, payload = {}) {
    const target = targetDevice.value
    try {
      await api.post(`/api/cast/targets/${encodeURIComponent(target.id)}/commands`, {
        command,
        payload,
      })
      if (targetDevice.value?.id === target.id) await loadCastTargetStatus(target)
      return true
    } catch (error) {
      logger.error('[RemoteControl] Cast target command failed:', error)
      return false
    }
  }

  async function loadCastTargetStatus(target = targetDevice.value) {
    if (!target || !isNativeCastTarget(target) || !target.id) {
      targetCastStatus.value = null
      targetCastStatusError.value = null
      return null
    }
    const version = ++sessionVersion
    targetCastStatusLoading.value = true
    targetCastStatusError.value = null
    try {
      const response = await api.get(`/api/cast/targets/${encodeURIComponent(target.id)}/status`)
      if (version !== sessionVersion) return null
      targetCastStatus.value = response.data || null
      return targetCastStatus.value
    } catch (error) {
      if (version !== sessionVersion) return null
      targetCastStatus.value = null
      targetCastStatusError.value = error
      logger.warn('[RemoteControl] Failed to load cast target status:', error)
      return null
    } finally {
      if (version === sessionVersion) targetCastStatusLoading.value = false
    }
  }

  function isCommandSupported(command) {
    return supportedCommands.value.includes(command)
  }

  function deviceSessionEndpoint(command) {
    if (command === 'play_media') return 'play-media'
    if (command === 'play_queue') return 'play-queue'
    if (command === 'play_command') return 'playing'
    if (command === 'message') return 'message'
    return 'commands'
  }

  function deviceSessionPayload(command, payload = {}) {
    const fromDeviceId = authStore.deviceId || undefined
    if (command === 'play_media') {
      return {
        media_guid: payload.media_guid,
        media_type: payload.media_type,
        media_title: payload.media_title,
        file_guid: payload.file_guid,
        from_device_id: fromDeviceId,
      }
    }
    if (command === 'play_queue') {
      return {
        items: payload.items || [],
        start_index: payload.start_index ?? 0,
        start_position_seconds: payload.start_position_seconds,
        from_device_id: fromDeviceId,
      }
    }
    if (command === 'play_command') {
      return {
        item_ids: payload.item_ids || [],
        ...(payload.media_type ? { media_type: payload.media_type } : {}),
        ...(payload.replace_media_id ? { replace_media_id: payload.replace_media_id } : {}),
        play_command: payload.play_command || 'play_now',
        start_index: payload.start_index,
        start_position_seconds: payload.start_position_seconds,
        media_source_id: payload.media_source_id,
        audio_stream_index: payload.audio_stream_index,
        subtitle_stream_index: payload.subtitle_stream_index,
        from_device_id: fromDeviceId,
      }
    }
    if (command === 'message') {
      return {
        title: payload.title,
        text: payload.text || payload.message || '',
        timeout_seconds: payload.timeout_seconds,
        from_device_id: fromDeviceId,
      }
    }
    return {
      command,
      payload,
      from_device_id: fromDeviceId,
    }
  }

  async function loadTargetSession(device = targetDevice.value) {
    const version = ++sessionVersion
    targetSessionLoading.value = false
    if (!device || isNativeCastTarget(device) || !device.device_id) {
      targetSession.value = null
      targetSessionError.value = null
      return null
    }

    const atRequest = latestPlayback
    targetSessionLoading.value = true
    targetSessionError.value = null
    try {
      const response = await api.get(
        `/api/devices/by-id/${encodeURIComponent(device.device_id)}/session`,
      )
      if (version !== sessionVersion) return null
      const session = response.data || null
      // Keep capabilities/queue from the snapshot, but never undo a newer WebSocket update.
      if (
        session &&
        latestPlayback &&
        (atRequest !== latestPlayback ||
          Date.parse(latestPlayback.updated_at) > Date.parse(session.now_playing?.updated_at))
      ) {
        session.now_playing = latestPlayback.media_guid ? latestPlayback : null
      } else {
        latestPlayback = null
      }
      targetSession.value = session
      if (targetDevice.value?.device_id === device.device_id && session?.device) {
        targetDevice.value = { ...targetDevice.value, ...session.device }
      }
      return session
    } catch (error) {
      if (version !== sessionVersion) return null
      if (latestPlayback !== atRequest) return targetSession.value
      targetSession.value = null
      targetSessionError.value = error
      logger.error('[RemoteControl] Failed to load target session:', error)
      return null
    } finally {
      if (version === sessionVersion) targetSessionLoading.value = false
    }
  }

  function applyPlayback(status) {
    if (!status?.device_id || targetDevice.value?.device_id !== status.device_id) return false
    const previous = latestPlayback || targetNowPlaying.value
    if (Date.parse(status.updated_at) < Date.parse(previous?.updated_at)) return false
    latestPlayback = status
    targetSessionError.value = null
    targetDevice.value.is_ws_connected = true
    targetDevice.value.is_playing = status.is_playing
    targetDevice.value.current_media_title = status.media_title
    targetSession.value = {
      ...targetSession.value,
      now_playing: status.media_guid ? status : null,
    }
    return true
  }

  async function sendDeviceSessionCommand(command, payload = {}, device = targetDevice.value) {
    if (!device?.device_id) return false
    try {
      const endpoint = deviceSessionEndpoint(command)
      await api.post(
        `/api/devices/by-id/${encodeURIComponent(device.device_id)}/${endpoint}`,
        deviceSessionPayload(command, payload),
      )
      if (device.device_id !== targetDevice.value?.device_id) return true
      loadTargetSession(device).catch((error) =>
        logger.warn('[RemoteControl] Target session refresh failed:', error),
      )
      return true
    } catch (error) {
      logger.error('[RemoteControl] Device session command failed:', error)
      return false
    }
  }

  async function sendRemoteCommand(command, payload = {}) {
    if (!targetDevice.value) {
      logger.warn('[RemoteControl] No target device set')
      return false
    }

    if (isNativeCastTarget(targetDevice.value)) {
      return sendCastTargetCommand(command, payload)
    }

    return sendDeviceSessionCommand(command, payload)
  }

  // Send play_media command to start a specific media item on remote device
  function sendPlayMediaCommand(mediaType, mediaGuid, mediaTitle, fileGuid = null) {
    return sendRemoteCommand('play_media', {
      media_type: mediaType,
      media_guid: mediaGuid,
      media_title: mediaTitle,
      file_guid: fileGuid,
    })
  }

  function sendPlayCommand(itemIds, options = {}, destination = null) {
    const payload = {
      item_ids: itemIds,
      ...(options.mediaType ? { media_type: options.mediaType } : {}),
      ...(options.music && { music: options.music }),
      ...(options.replaceMediaId ? { replace_media_id: options.replaceMediaId } : {}),
      play_command: options.playCommand || options.play_command || 'play_now',
      start_index: options.startIndex ?? options.start_index,
      start_position_seconds: options.startPositionSeconds ?? options.start_position_seconds,
      media_source_id: options.mediaSourceId || options.media_source_id,
      audio_stream_index: options.audioStreamIndex ?? options.audio_stream_index,
      subtitle_stream_index: options.subtitleStreamIndex ?? options.subtitle_stream_index,
    }
    // A handoff probes a connected Streamarr player before selecting it as a target.
    return destination
      ? sendDeviceSessionCommand('play_command', payload, destination)
      : sendRemoteCommand('play_command', payload)
  }

  // Send pause command to remote device
  function sendPauseCommand() {
    return sendRemoteCommand('pause')
  }

  // Send resume command to remote device
  function sendResumeCommand() {
    return sendRemoteCommand('resume')
  }

  // Send stop command to remote device
  function sendStopCommand() {
    return sendRemoteCommand('stop')
  }

  // Send seek command to remote device
  function sendSeekCommand(position) {
    return sendRemoteCommand('seek', { position })
  }

  // Send volume command to remote device
  function sendVolumeCommand(level) {
    return sendRemoteCommand('volume', { level })
  }

  // Send mute toggle command to remote device
  function sendMuteCommand() {
    return sendRemoteCommand('mute')
  }

  function sendMessageCommand({ title = null, text, timeoutSeconds = null } = {}) {
    return sendRemoteCommand('message', {
      title,
      text,
      timeout_seconds: timeoutSeconds,
    })
  }

  // Send next episode/track command to remote device
  function sendNextCommand() {
    return sendRemoteCommand('next')
  }

  // Send previous episode/track command to remote device
  function sendPreviousCommand() {
    return sendRemoteCommand('previous')
  }

  // Send skip forward command to remote device
  function sendSkipForwardCommand(seconds = 10) {
    return sendRemoteCommand('skip_forward', { seconds })
  }

  // Send skip backward command to remote device
  function sendSkipBackwardCommand(seconds = 10) {
    return sendRemoteCommand('skip_backward', { seconds })
  }

  // Clear remote controlled state
  function clearRemoteControlled() {
    isRemoteControlled.value = false
    remoteController.value = null
  }

  return {
    // State
    targetDevice,
    targetSession,
    targetSessionLoading,
    targetSessionError,
    targetCastStatus,
    targetCastStatusLoading,
    targetCastStatusError,
    isRemoteControlled,
    remoteController,

    // Computed
    isControllingRemote,
    hasRemoteTarget,
    targetCapabilities,
    targetNowPlaying,
    targetQueueState,
    supportedCommands,
    supportsVolumeControl,
    supportsQueueControl,
    supportsDisplayMessage,

    // Actions
    registerGameSwitch,
    openRemoteGame,
    takeRemoteGame,
    setTargetDevice,
    clearTargetDevice,
    isNativeCastTarget,
    playbackProfileForTarget,
    playbackOptionsForTarget,
    loadTargetSession,
    applyPlayback,
    loadCastTargetStatus,
    isCommandSupported,
    sendRemoteCommand,
    sendCastTargetCommand,
    sendDeviceSessionCommand,
    sendPlayMediaCommand,
    sendPlayCommand,
    sendPauseCommand,
    sendResumeCommand,
    sendStopCommand,
    sendSeekCommand,
    sendVolumeCommand,
    sendMuteCommand,
    sendMessageCommand,
    sendNextCommand,
    sendPreviousCommand,
    sendSkipForwardCommand,
    sendSkipBackwardCommand,
    clearRemoteControlled,
  }
}
