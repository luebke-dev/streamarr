import { nativePlugin } from './plugin'
import { logger } from 'src/shared/utils/logger'

export function androidGameLens(point) {
  nativePlugin()
    ?.gameLens?.(point)
    ?.catch(() => {})
}

export async function setAndroidGameMode(enabled, controllers = 1) {
  const plugin = nativePlugin()
  if (!plugin?.setGameMode) return false
  try {
    await plugin.setGameMode({ enabled, ...(controllers > 1 ? { controllers } : {}) })
    return true
  } catch (error) {
    logger.warn('Android-Spielmodus nicht verfügbar', error)
    return false
  }
}

// Keep signalling and the Coordinator input protocol in the shared client.
export const listenAndroidPad = (callback) => listenGameEvent('game:pad', callback)
export const listenGameNetwork = (callback) => listenGameEvent('game:network', callback)
function listenGameEvent(name, callback) {
  const listener = nativePlugin()?.addListener?.(name, callback)
  return () =>
    Promise.resolve(listener)
      .then((handle) => handle?.remove())
      .catch(() => {})
}

export async function androidGameNetwork() {
  try {
    return (await nativePlugin()?.gameRtc?.({ action: 'network' })) ?? {}
  } catch {
    return {}
  }
}

export async function androidGameCodecs({ width, height }, fps) {
  try {
    const codecs = await nativePlugin()?.gameRtc?.({ action: 'capabilities', width, height, fps })
    return ['av1', 'hevc', 'h264'].filter((codec) => codecs?.[codec])
  } catch {
    return []
  }
}

let nextPeerId = 0
export function androidGamePeer(onEvent) {
  const plugin = nativePlugin()
  if (!plugin?.gameRtc || !plugin.addListener) return null
  const id = String(++nextPeerId)
  const call = (action, data) => plugin.gameRtc({ id, action, ...data })
  let closed = false
  let timer
  const listener = Promise.resolve(
    plugin.addListener('game:rtc', (event) => {
      if (!closed && event.id === id) onEvent(event)
    }),
  )
  return {
    id,
    async answer(sdp, iceServers, volume = 1, fps = 60, pacing = 'balanced', transport = {}) {
      await listener
      if (closed) throw new Error('Peer closed')
      try {
        return await Promise.race([
          call('open', { sdp, iceServers, volume, fps, pacing, ...transport }),
          new Promise((_, reject) => {
            timer = setTimeout(() => reject(new Error('Android WebRTC timeout')), 8000)
          }),
        ])
      } finally {
        clearTimeout(timer)
      }
    },
    armInputProbe: () => call('inputProbe'),
    setDisplayRate: (fps) => call('displayRate', { fps }),
    setVolume: (volume) => call('volume', { volume }),
    addIceCandidate: (data) => call('ice', data),
    send: (message) => call('send', { message }),
    sendPad: (messages, eventTime) => call('sendPad', { messages, eventTime }),
    async getStats() {
      const {
        rows,
        frequency,
        inputProbe,
        inputDispatchMs,
        renderMs,
        rendered,
        renderSkipped,
        frameP95,
        chargeUah,
        battery,
        phone,
        charging,
        needsAccess,
        powerSave,
        warm,
        hot,
        cellular,
        network,
        downstreamKbps,
      } = await call('stats')
      return Object.assign(new Map(rows.map((row) => [row.id, row])), {
        frequency,
        inputProbe,
        inputDispatchMs,
        renderMs,
        rendered,
        renderSkipped,
        frameP95,
        chargeUah,
        battery,
        phone,
        charging,
        needsAccess,
        powerSave,
        warm,
        hot,
        cellular,
        network,
        downstreamKbps,
      })
    },
    close() {
      if (closed) return
      closed = true
      clearTimeout(timer)
      listener.then((handle) => handle.remove()).catch(() => {})
      call('close').catch(() => {})
    },
  }
}

export function setWebGameReady(ready) {
  nativePlugin()
    ?.webGameReady?.({ ready })
    ?.catch?.(() => {})
}

export function requestControllerBattery() {
  return nativePlugin()?.gameBatteryAccess?.()
}

export function androidRumble(strength, duration, phone = false) {
  nativePlugin()
    ?.gameRumble?.({ strength, duration, ...(phone ? { phone: true } : {}) })
    ?.catch(() => {})
}
