import { waitForRunner } from 'src/features/gaming/sessions/waitForRunner'
import { ref, watch } from 'vue'
import { useCoordinatorStreaming } from 'src/features/gaming/streaming/useCoordinatorStreaming'
import {
  couchScreen,
  launchGameSession,
  renewGameTicket,
} from 'src/features/gaming/sessions/coordinatorService'
import { endOwnGame } from 'src/features/gaming/sessions/gameSessions'
import { neutral } from 'src/features/gaming/controllers/gamepads'

// A slot holds either our own fresh session or an explicitly paired pad-only
// display. The latter must never go through the owner's stop/reconnect paths.
export function useCouchScreen(seat, index, native) {
  const phase = ref('queued')
  const volume = ref(index === 0 ? 85 : 0)
  const code = ref('')
  const video = ref()
  const needsPlay = ref(false)
  const paired = seat.kind === 'account'
  let grant,
    session,
    timer,
    closed = false,
    busy = false,
    attached = false,
    renewal = 0
  const display = (action, screen = grant) => couchScreen('display', { ...screen, action })
  const renew = () => (paired ? display('ticket') : renewGameTicket(session.session_id))
  const stream = native
    ? null
    : useCoordinatorStreaming({
        controllerOnly: true,
        renewTicket: renew,
        onDetached: () => {
          phase.value = 'failed'
        },
        onAutoplayBlocked: () => {
          needsPlay.value = true
        },
        rumbleEnabled: false,
      })
  if (stream) {
    watch(stream.status, (status) => {
      if (closed) return
      if (status === 'streaming') phase.value = 'playing'
      else if (['interrupted', 'error'].includes(status)) phase.value = 'failed'
      else if (['reconnecting', 'connected'].includes(status)) phase.value = 'connecting'
    })
    watch(volume, () => stream.setGameVolume(volume.value / 100))
  }
  async function connect(retry = false) {
    phase.value = 'connecting'
    needsPlay.value = false
    const player = index
    if (native) {
      await native({
        action: 'attach',
        player,
        ...(paired ? { pair: grant } : { session: session.session_id, media: seat.mediaId }),
      })
    } else {
      const data = retry || paired ? await renew() : session
      if (closed) return
      if (paired) session = data
      stream.bindVideo(video.value)
      stream.setGameVolume(volume.value / 100)
      stream.connectWebSocket(
        session.session_id,
        data.ws_ticket,
        data.ice_servers,
        session.websocket_url,
        ['h264'],
      )
    }
    attached = true
  }

  function tick(delay) {
    clearTimeout(timer)
    if (!closed) timer = setTimeout(check, delay)
  }

  async function check() {
    if (closed || !grant) return
    const generation = renewal
    try {
      const result = await display(attached ? 'heartbeat' : 'poll')
      if (closed || generation !== renewal) return
      if (!attached && result.status === 'ready') await connect()
      if (!attached && result.status === 'starting') phase.value = 'launching'
      tick(attached ? 9000 : 1600)
    } catch (error) {
      if (closed || generation !== renewal) return
      if ([403, 404].includes(error.response?.status)) {
        phase.value = 'expired'
        await disconnect()
        grant = null
        code.value = ''
      } else if (attached) {
        tick(3000)
      } else {
        phase.value = 'failed'
      }
    }
  }

  async function disconnect() {
    if (attached && native) await native({ action: 'detach', player: index }).catch(() => {})
    attached = false
    await stream?.stopStream()
  }

  async function release() {
    clearTimeout(timer)
    renewal++
    await disconnect()
    const old = grant
    grant = null
    code.value = ''
    const own = !paired && session?.session_id
    session = null
    if (old)
      await display('close', old).catch((error) => {
        if (error.response?.status !== 404) throw error
      })
    if (own)
      await endOwnGame(own).catch((error) => {
        if (error.response?.status !== 404) throw error
      })
  }

  async function start() {
    if (busy || closed) return
    busy = true
    phase.value = 'launching'
    try {
      if (paired) {
        if (grant) await release()
        if (closed) return
        const data = await couchScreen('create', { media_id: seat.mediaId, slot: index + 1 })
        grant = { room: data.room, code: data.code }
        if (closed) return await release()
        code.value = data.code
        phase.value = 'pair'
        tick(1200)
      } else {
        const retry = Boolean(session)
        if (!session)
          session = await waitForRunner(
            () =>
              launchGameSession(seat.mediaId, {
                couch: seat.kind,
                width: 1280,
                height: 720,
                bitrateKbps: 6000,
              }),
            () => closed,
            (pending) => {
              phase.value = pending ? 'preparingRunner' : 'launching'
            },
          )
        if (closed) return await release()
        await connect(retry)
      }
    } catch (error) {
      if (closed) return
      const status = error.response?.status
      if (status === 404) session = null
      phase.value = { 409: 'download', 423: 'busy', 429: 'full' }[status] || 'failed'
    } finally {
      busy = false
    }
  }

  function pad(state) {
    if (stream?.streaming.value && !closed) stream.syncGamepad(state || neutral)
  }
  async function close() {
    closed = true
    return release()
  }

  function controllerTarget() {
    if (closed || phase.value !== 'playing') return null
    if (paired) return grant ? { display: { room: grant.room, code: grant.code } } : null
    return session?.session_id ? { session_id: session.session_id } : null
  }

  return { seat, index, phase, volume, video, code, start, close, pad, needsPlay, controllerTarget }
}
