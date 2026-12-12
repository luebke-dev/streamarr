import { ref, onUnmounted, watch } from 'vue'
import {
  androidGamePeer,
  androidRumble,
  setWebGameReady,
  listenAndroidPad,
} from 'src/services/nativePlayerCapacitor'
import { logger } from 'src/utils/logger'
import { getServerUrl } from 'src/utils/authStorage'
import { padReader } from 'src/utils/tvNavigation'
import { useInterval } from 'src/composables/useInterval'

// An accepted answer cannot be replaced without a new offer. Give a retry
// the WebView path if Android failed to deliver the first frame.
let retryInWebView = false

/** Shared signalling, statistics and input for Lightrays sessions. */
export function useLightraysStreaming({
  android = false,
  onDetached,
  onInputReset,
  onPadMenu,
  quality,
  rumbleEnabled = true,
  phoneRumble,
  renewTicket,
  attached = false,
  nativeInput,
  nativeQuality,
} = {}) {
  // ── Reactive state ──
  const status = ref(nativeInput ? 'streaming' : 'idle') // idle | pending | connected | streaming | error
  const statusText = ref('')
  const streaming = ref(Boolean(nativeInput))
  // Controller status, surfaced so the UI can show whether a pad is active.
  const controllerConnected = ref(false)
  const controllerName = ref('')
  const stats = ref({
    mbps: '0.0',
    fps: 0,
    frames: 0,
    rtt: 0,
    jitter: 0,
    packetsLost: 0,
    resolution: '',
    codec: '',
    decodeTime: 0,
  })

  // ── Internal refs ──
  let ws = null
  let pc = null
  let dataChannel = null
  let pointerLocked = false
  let videoEl = null
  let gameVolume = 1
  function setGameVolume(volume) {
    gameVolume = Math.min(1, Math.max(0, volume))
    if (videoEl) videoEl.volume = gameVolume
    pc?.setVolume?.(gameVolume).catch((error) => logger.debug('Game audio', error))
  }
  let streamContainerEl = null
  let currentBaseUrl = ''
  let iceServers = [{ urls: 'stun:stun.l.google.com:19302' }]
  let remoteDescriptionSet = false
  let pendingCandidates = []
  let lastSentResize = { w: 0, h: 0 }

  function setStatus(s, text) {
    status.value = s
    statusText.value = text
  }

  // ── Launch ──
  async function launchApp(baseUrl, appConfig, { width, height, fps, bitrateKbps }) {
    currentBaseUrl = baseUrl.replace(/\/$/, '')
    setStatus('pending', 'Launching…')
    try {
      const res = await fetch(`${currentBaseUrl}/api/launch`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          width,
          height,
          fps,
          bitrate_kbps: bitrateKbps,
          title: appConfig.title,
          runtime_profile: appConfig.runtime_profile || 'gow-steam',
          app_id: appConfig.app_id,
          keyboard_layout: appConfig.keyboard_layout,
          start_virtual_compositor: appConfig.start_virtual_compositor,
          start_audio_server: appConfig.start_audio_server,
        }),
      })
      const data = await res.json()
      if (data.error) {
        setStatus('error', data.error)
        return
      }
      if (data.ice_servers && data.ice_servers.length > 0) {
        iceServers = data.ice_servers
      }
      connectWebSocket(
        data.session_id,
        data.ws_ticket || '',
        data.ice_servers || [],
        data.websocket_url || data.ws_url,
      )
    } catch (e) {
      setStatus('error', 'Launch failed: ' + e.message)
      logger.error('Lightrays launch failed:', e)
    }
  }

  // ── WebSocket signaling ──
  let msgQueue = Promise.resolve()

  let resumeSession, reconnectTimer, connectTimeout
  let reconnectAttempts = 0
  // Retries always use the existing session. Leave media mounted even if
  // automatic recovery times out so the user can retry or leave explicitly.
  function interrupted() {
    closeTransport(true)
    setStatus('interrupted', 'Disconnected')
  }
  function retryConnection() {
    if (status.value !== 'interrupted' || !resumeSession) return
    reconnectAttempts = 1
    setStatus('reconnecting', 'Reconnecting…')
    resumeSession()
  }
  function transportLost() {
    if (!ws || status.value === 'error') return
    if (reconnectAttempts >= 2) return interrupted()
    if (!streaming.value && !reconnectAttempts) {
      setStatus('error', 'Disconnected')
      return
    }
    const resume = resumeSession
    closeTransport(true)
    setStatus('reconnecting', 'Reconnecting…')
    // LightRays retains the running compositor during a short disconnect.
    // Reuse only this session's ticket. Never issue another launch POST.
    const deadline = Date.now() + 24000
    function whenOnline() {
      if (resume !== resumeSession) return
      if (Date.now() > deadline) return interrupted()
      if (document.hidden || navigator.onLine === false || (android && !document.hasFocus())) {
        reconnectTimer = setTimeout(whenOnline, 500)
        return
      }
      resume()
    }
    reconnectTimer = setTimeout(whenOnline, ++reconnectAttempts * 3000)
  }
  function connectWebSocket(sid, ticket, iceServersConfig, websocketUrl) {
    if (iceServersConfig && iceServersConfig.length > 0) {
      iceServers = iceServersConfig
    }
    const url = resolveWebSocketUrl(websocketUrl, sid)
    const protocols = ticket ? ['lightrays', ticket] : ['lightrays']
    const socket = new WebSocket(url, protocols)
    ws = socket
    resumeSession = async function resume() {
      let refreshed = ticket
      if (ticket && renewTicket) {
        try {
          const renewed = await renewTicket(sid)
          refreshed = typeof renewed === 'string' ? renewed : renewed?.ws_ticket
          if (Array.isArray(renewed?.ice_servers)) {
            iceServersConfig = renewed.ice_servers
            iceServers = iceServersConfig
          }
          if (!refreshed) throw new Error('Empty game ticket')
        } catch (error) {
          if ([401, 403, 404].includes(error.response?.status)) {
            if (resume === resumeSession) interrupted()
            return
          }
          // Never replay a takeover ticket. A fresh join must preserve
          // connections established while this client was offline.
          if (attached) {
            if (resume !== resumeSession) return
            if (reconnectAttempts >= 2) return interrupted()
            reconnectAttempts++
            reconnectTimer = setTimeout(() => {
              if (resume === resumeSession) void resume()
            }, 3000)
            return
          }
          refreshed = ticket
        }
      }
      if (resume === resumeSession) connectWebSocket(sid, refreshed, iceServersConfig, websocketUrl)
    }
    if (reconnectAttempts)
      connectTimeout = setTimeout(() => {
        if (socket === ws && !streaming.value) transportLost()
      }, 8000)

    ws.onopen = () => {
      if (socket === ws && !reconnectAttempts)
        setStatus('connected', 'Connected — waiting for stream…')
    }

    ws.onmessage = (event) => {
      // Serialize all message handling to prevent race conditions
      msgQueue = msgQueue
        .then(() => socket === ws && processMessage(event))
        .catch((e) => {
          if (socket !== ws) return
          if (reconnectAttempts) transportLost()
          else if (!remoteDescriptionSet) setStatus('error', 'Stream negotiation failed')
          logger.error('Lightrays signaling error:', e)
        })
    }

    ws.onclose = () => {
      if (ws === socket) transportLost()
    }
    // A WebSocket error is followed by close. Handle the failure once there.
    ws.onerror = () => {
      if (ws === socket) logger.debug('Lightrays WebSocket error')
    }
  }

  function resolveWebSocketUrl(websocketUrl, sid) {
    const fallbackPath = `/api/lightrays-ws/${sid}`
    const value = websocketUrl || fallbackPath
    if (value.startsWith('ws://') || value.startsWith('wss://')) {
      return value
    }
    if (value.startsWith('http://') || value.startsWith('https://')) {
      return value.replace(/^http:/, 'ws:').replace(/^https:/, 'wss:')
    }
    const serverUrl = getServerUrl()
    if (serverUrl) {
      const absolute = new URL(value.startsWith('/') ? value : `/${value}`, serverUrl)
      return absolute
        .toString()
        .replace(/^http:/, 'ws:')
        .replace(/^https:/, 'wss:')
    }
    const proto = location.protocol === 'https:' ? 'wss:' : 'ws:'
    const path = value.startsWith('/') ? value : `/${value}`
    return `${proto}//${location.host}${path}`
  }

  async function processMessage(event) {
    const msg = JSON.parse(event.data)
    if (msg.type === 'detached') {
      await stopStream()
      onDetached?.()
    } else if (msg.type === 'rumble') {
      rumble(msg)
    } else if (msg.type === 'offer') {
      await handleOffer(msg.sdp)
    } else if (msg.type === 'ice') {
      const candidate = {
        candidate: msg.candidate,
        sdpMLineIndex: msg.sdpMLineIndex,
        sdpMid: msg.sdpMid ?? null,
      }
      if (pc && remoteDescriptionSet) {
        await pc.addIceCandidate(candidate)
      } else {
        pendingCandidates.push(candidate)
      }
    } else if (msg.type === 'container_died') {
      setStatus('error', `Container exited (code ${msg.exit_code ?? '?'})`)
      await stopStream(true)
    } else if (reconnectAttempts && msg.error === 'session already has an active stream') {
      transportLost()
    } else if (msg.error) {
      if (reconnectAttempts) interrupted()
      else setStatus('error', msg.error)
    }
  }

  // ── WebRTC ──
  let nativeVideo = false,
    frameWidth = 0,
    frameHeight = 0
  let frameTimeout
  let still
  function freezeVideo() {
    // SurfaceView keeps its last buffer. For the WebView and browsers take
    // one copy before dropping the MediaStream, never a per-frame screenshot.
    if (still || nativeVideo || !videoEl?.parentElement || videoEl.readyState < 2) return
    try {
      const canvas = document.createElement('canvas')
      canvas.width = videoEl.videoWidth
      canvas.height = videoEl.videoHeight
      canvas.getContext('2d').drawImage(videoEl, 0, 0)
      canvas.style.cssText =
        'position:absolute;inset:0;width:100%;height:100%;object-fit:contain;pointer-events:none'
      canvas.style.clipPath = videoEl.style.clipPath
      canvas.setAttribute('aria-hidden', 'true')
      videoEl.after(canvas)
      still = canvas
    } catch (error) {
      logger.debug('Last video frame unavailable', error)
    }
  }
  function clearStill() {
    still?.remove()
    still = null
    if (!nativeVideo) document.body.classList.remove('streamarr-native-video')
  }
  function resetVideo(keepFrame = false) {
    if (android && !nativeVideo && videoEl?.srcObject) setWebGameReady(false)
    frameWidth = frameHeight = 0
    clearTimeout(frameTimeout)
    nativeVideo = false
    if (!keepFrame) clearStill()
  }

  async function tryAndroidPeer(sdp) {
    const socket = ws
    if (retryInWebView) {
      retryInWebView = false
      return false
    }
    const candidates = []
    let answered = false
    const peer = androidGamePeer((event) => {
      if (peer !== pc || socket !== ws) return
      if (event.type === 'ice') {
        const ice = JSON.stringify({
          type: 'ice',
          candidate: event.candidate,
          sdpMLineIndex: event.sdpMLineIndex,
        })
        if (!answered) candidates.push(ice)
        else if (socket.readyState === WebSocket.OPEN) socket.send(ice)
      } else if (event.type === 'size') {
        frameWidth = event.width
        frameHeight = event.height
      } else if (event.type === 'frame') {
        clearTimeout(frameTimeout)
        if (!nativeVideo) ws?.send(JSON.stringify({ type: 'ready' }))
        nativeVideo = true
        clearStill()
        document.body.classList.add('streamarr-native-video')
        streaming.value = true
        setStatus('streaming', 'Streaming')
        startStats()
        syncAndroidPad()
      } else if (event.type === 'channel') {
        dataChannel = event.open
          ? {
              readyState: 'open',
              send(message) {
                peer.send(message).catch(() => {
                  if (peer === pc && socket.readyState === WebSocket.OPEN) socket.send(message)
                })
              },
            }
          : null
        syncAndroidPad()
      } else if (event.type === 'failed') {
        retryInWebView = !nativeVideo
        transportLost()
      }
    })
    if (!peer) return false
    pc = peer
    let answer
    try {
      answer = await peer.answer(sdp, iceServers, gameVolume)
      if (!answer.sdp || /^m=video 0 /m.test(answer.sdp)) throw new Error('Video rejected')
    } catch (error) {
      if (peer !== pc) return true
      peer.close()
      pc = null
      logger.debug('Using WebView WebRTC', error)
      return false
    }
    if (peer !== pc || socket.readyState !== WebSocket.OPEN) return true
    remoteDescriptionSet = true
    socket.send(JSON.stringify({ type: 'answer', sdp: answer.sdp }))
    answered = true
    for (const ice of candidates) socket.send(ice)
    frameTimeout = setTimeout(() => {
      if (peer === pc && !nativeVideo) {
        retryInWebView = true
        setStatus('error', 'No video received')
      }
    }, 20000)
    for (const ice of pendingCandidates.splice(0)) await peer.addIceCandidate(ice)
    return true
  }

  async function handleOffer(sdp) {
    // A fresh offer comes in every time the server rebuilds the WebRTC
    // pipeline (resize, for example). Close the previous peer connection
    // before replacing it — otherwise tracks from the old pipeline keep
    // feeding stale frames into videoEl and the new stream stays black
    // until GC catches up.
    if (pc) {
      try {
        pc.close()
      } catch (e) {
        // PeerConnection close can throw if already closed; safe to ignore
        logger.debug('PeerConnection close threw', e)
      }
      pc = null
    }
    resetVideo(reconnectAttempts > 0)
    dataChannel = null
    remoteDescriptionSet = false
    if (android) {
      streaming.value = false
      if ((await tryAndroidPeer(sdp)) || !ws) return
    }
    pc = new RTCPeerConnection({
      iceServers,
    })

    const connection = pc
    pc.ontrack = (event) => {
      if (!videoEl || connection !== pc) return
      // Ask the receiver for the shortest available playout delay.
      try {
        if (event.receiver && 'jitterBufferTarget' in event.receiver) {
          event.receiver.jitterBufferTarget = 0
        }
      } catch (error) {
        logger.debug('Receiver keeps its default playout delay', error)
      }
      if (event.streams?.[0]) {
        videoEl.srcObject = event.streams[0]
      } else {
        const tracks = videoEl.srcObject?.getTracks?.() || []
        videoEl.srcObject = new MediaStream([
          ...tracks.filter((track) => track.kind !== event.track.kind),
          event.track,
        ])
      }
      if (event.track.kind === 'video') {
        const ready = () => {
          if (connection !== pc) return
          clearStill()
          if (android) setWebGameReady(true)
          streaming.value = true
          setStatus('streaming', 'Streaming')
          startStats()
          syncAndroidPad()
          ws?.send(JSON.stringify({ type: 'ready' }))
        }
        if (videoEl.requestVideoFrameCallback) videoEl.requestVideoFrameCallback(ready)
        else videoEl.addEventListener('playing', ready, { once: true })
      }
      videoEl.volume = gameVolume
      videoEl.muted = false
      videoEl.play().catch((e) => logger.debug('Autoplay prevented:', e.message))
    }

    pc.ondatachannel = (event) => {
      if (connection !== pc) return
      if (event.channel.label === 'input') {
        dataChannel = event.channel
        event.channel.onopen = syncAndroidPad
        syncAndroidPad()
      }
    }

    pc.onicecandidate = (event) => {
      if (connection !== pc) return
      if (event.candidate && ws?.readyState === WebSocket.OPEN) {
        ws.send(
          JSON.stringify({
            type: 'ice',
            candidate: event.candidate.candidate,
            sdpMLineIndex: event.candidate.sdpMLineIndex,
          }),
        )
      }
    }

    pc.oniceconnectionstatechange = () => {
      if (pc !== connection) return
      if (pc.iceConnectionState === 'failed') {
        transportLost()
      }
    }

    await connection.setRemoteDescription(new RTCSessionDescription({ type: 'offer', sdp }))
    if (pc !== connection) return
    remoteDescriptionSet = true

    // Drain any ICE candidates that arrived before remote description was set
    for (const c of pendingCandidates) {
      await connection.addIceCandidate(c)
    }
    pendingCandidates = []

    const answer = await connection.createAnswer()
    await connection.setLocalDescription(answer)
    if (pc !== connection || ws?.readyState !== WebSocket.OPEN) return
    ws.send(JSON.stringify({ type: 'answer', sdp: answer.sdp }))
  }

  // ── Input ──
  function inputTransport() {
    if (nativeInput) return nativeInput
    if (dataChannel?.readyState === 'open') return dataChannel
    return ws?.readyState === WebSocket.OPEN ? ws : null
  }

  function sendInput(msg) {
    if (nativeInput) return nativeInput(msg)
    inputTransport()?.send(JSON.stringify(msg))
  }

  const heldKeys = new Set()
  const heldButtons = new Set()
  function key(code, pressed) {
    if (!code || !streaming.value || (pressed && suspended)) return
    if (pressed) heldKeys.add(code)
    else if (!heldKeys.delete(code)) return
    sendInput({ type: 'key', code, pressed })
  }
  function mouseButton(button, pressed) {
    if (!streaming.value || (pressed && suspended)) return
    if (pressed) heldButtons.add(button)
    else if (!heldButtons.delete(button)) return
    sendInput({ type: 'mousebutton', button, pressed })
  }
  function moveMouse(dx, dy) {
    if (streaming.value && !suspended) sendInput({ type: 'mousemove', dx, dy })
  }
  function releaseInputs() {
    for (const code of heldKeys) key(code, false)
    for (const button of heldButtons) mouseButton(button, false)
    heldKeys.clear()
    heldButtons.clear()
  }
  function onKeydown(e) {
    if (!streaming.value) return
    if (suspended || e.target?.closest?.('.video-picker, .exit-card')) return
    if (e.ctrlKey && e.key === 'm') return
    e.preventDefault()
    e.stopPropagation()
    key(e.code, true)
  }

  function onKeyup(e) {
    if (!streaming.value) return
    if ((suspended || e.target?.closest?.('.video-picker, .exit-card')) && !heldKeys.has(e.code))
      return
    if (e.ctrlKey && e.key === 'm') return
    e.preventDefault()
    e.stopPropagation()
    key(e.code, false)
  }

  // Lightrays uses W3C positions. Keep the two triggers separate from
  // the four stick axes even when an Xbox pad exposes Linux joystick order.
  const GAMEPAD_AXIS_EPSILON = 0.01
  let gamepadRafId = null
  let gamepadIndex = null
  let gamepadTransport = null
  let previous = null
  let suspended = false
  let rawXbox = false
  const xboxButtons = [0, 1, 2, 3, 4, 5, -1, -1, 6, 7, 9, 10, 11, 12, 13, 14]
  const neutral = { buttons: Array(16).fill(false), sticks: [0, 0, 0, 0], triggers: [0, 0] }

  function readGamepad(pad) {
    const axis = (i) => Math.max(-1, Math.min(1, pad.axes[i] || 0))
    const sticks = (rawXbox ? [0, 1, 3, 4] : [0, 1, 2, 3]).map(axis)
    const buttons = neutral.buttons.map((_, i) => {
      const button = pad.buttons[rawXbox ? xboxButtons[i] : i]
      return Boolean(button?.pressed || button?.value > 0.5)
    })
    if (rawXbox && pad.axes.length >= 8) {
      buttons.splice(12, 4, axis(7) < -0.5, axis(7) > 0.5, axis(6) < -0.5, axis(6) > 0.5)
    }
    const triggers = [0, 1].map((i) => {
      const button = pad.buttons[6 + i]
      const value = rawXbox ? (axis(i ? 5 : 2) + 1) / 2 : (button?.value ?? Number(buttons[6 + i]))
      return Math.round(Math.max(0, Math.min(1, value)) * 255)
    })
    // The digital event also feeds RetroArch. Send analog pressure last
    // because a digital edge writes 0/255 on the virtual Xbox device.
    buttons[6] = triggers[0] > 64
    buttons[7] = triggers[1] > 64
    return { buttons, sticks, triggers }
  }

  function syncGamepad(state) {
    const transport = inputTransport()
    if (!transport) {
      previous = null
      return
    }
    if (transport !== gamepadTransport) previous = null
    gamepadTransport = transport
    state.buttons.forEach((pressed, index) => {
      if (previous?.buttons[index] !== pressed) sendInput({ type: 'gamepadbutton', index, pressed })
    })
    state.triggers.forEach((value, index) => {
      if (previous?.triggers[index] !== value) sendInput({ type: 'gamepadtrigger', index, value })
    })
    const sticks = state.sticks.map((value, index) => {
      const last = previous?.sticks[index]
      if (last === value || (value !== 0 && Math.abs(last - value) < GAMEPAD_AXIS_EPSILON))
        return last
      sendInput({ type: 'gamepadaxis', stick: index < 2 ? 0 : 1, axis: index % 2, value })
      return value
    })
    previous = { ...state, sticks }
  }

  let vibrating = null
  let phoneTimer
  let pendingPhone

  // RDR can update both motors several times per frame. Give the phone motor
  // time to spin up before replacing a pulse, keeping only the latest update.
  const phoneHold = 55
  function phoneEffect(amplitude, duration) {
    const now = performance.now()
    const previous = vibrating?.phone ? vibrating : null
    if (previous && now < previous.holdUntil) {
      pendingPhone = { amplitude, end: now + duration }
      if (!phoneTimer)
        phoneTimer = setTimeout(
          () => {
            phoneTimer = null
            const update = pendingPhone
            pendingPhone = null
            phoneEffect(update.amplitude, Math.round(update.end - performance.now()))
          },
          Math.ceil(previous.holdUntil - now),
        )
      return
    }
    clearTimeout(phoneTimer)
    phoneTimer = pendingPhone = null
    if (!amplitude || duration <= 0) return stopRumble()
    const time = Math.max(phoneHold, duration)
    // Avoid restarting sustained effects for duplicate or near-identical samples.
    if (
      previous &&
      Math.abs(previous.amplitude - amplitude) < 10 &&
      previous.end > now + 250 &&
      now + time >= previous.end - phoneHold
    )
      return
    vibrating = {
      phone: true,
      amplitude,
      holdUntil: now + phoneHold,
      end: now + time,
      reset: () => androidRumble(0, 0, true),
    }
    androidRumble(amplitude, time, true)
  }

  function stopRumble() {
    clearTimeout(phoneTimer)
    phoneTimer = pendingPhone = null
    const actuator = vibrating
    vibrating = null
    if (!actuator) return
    try {
      actuator.reset?.()?.catch?.(() => {})
    } catch {
      // The controller may already have disconnected.
    }
  }

  if (android && phoneRumble) {
    watch(
      [streaming, phoneRumble, controllerConnected],
      ([playing, enabled, connected]) => {
        if (vibrating?.phone && (!playing || !enabled || connected)) stopRumble()
      },
      { flush: 'sync' },
    )
  }
  function rumble({ player, low, high, duration }) {
    const phone = android && !controllerConnected.value && phoneRumble?.value
    if (
      !(quality?.value.rumble ?? rumbleEnabled) ||
      player !== 0 ||
      !streaming.value ||
      suspended ||
      document.hidden ||
      (!phone && !androidPad && gamepadIndex === null)
    )
      return
    if (![low, high, duration].every(Number.isFinite)) return
    const gain = (quality?.value.rumbleStrength ?? 100) / 100
    if (!gain) return stopRumble()
    const peak = Math.max(0, low, high)
    const time = Math.min(5000, Math.round(duration))
    if (phone) {
      // Boost quieter game effects before applying the user's vibration limit.
      const level = Math.cbrt(Math.min(1, peak / 65535))
      return phoneEffect(Math.ceil(255 * gain * level), time)
    }
    if (duration <= 0 || !peak) return stopRumble()
    const strength = (n) => Math.min(1, Math.max(0, (gain * n) / 65535))
    if (androidPad) {
      vibrating = { reset: () => androidRumble(0, 0) }
      return androidRumble(Math.ceil(strength(peak) * 255), time)
    }
    try {
      const actuator = navigator.getGamepads?.()[gamepadIndex]?.vibrationActuator
      if (!actuator?.playEffect) return
      vibrating = actuator
      actuator
        .playEffect('dual-rumble', {
          duration: Math.min(duration, 5000),
          strongMagnitude: strength(low),
          weakMagnitude: strength(high),
        })
        ?.catch?.(() => {})
    } catch {
      // Haptics are optional, even on controllers reporting a vibration actuator.
    }
  }

  function releaseGamepad() {
    stopRumble()
    if (previous) syncGamepad(neutral)
    previous = null
    gamepadTransport = null
  }

  function touchGamepad(state) {
    if (controllerConnected.value || suspended || !streaming.value || document.hidden) return
    syncGamepad(state)
  }

  let androidPad = null
  let removePadListener
  let viewTimer
  function cancelView() {
    clearTimeout(viewTimer)
    viewTimer = undefined
  }
  const readMenu = padReader()
  let repeat
  function resetMenu() {
    clearTimeout(repeat)
    readMenu([], 0)
  }
  function navigateMenu(state = androidPad) {
    clearTimeout(repeat)
    if (!state || !menu || suspended || document.hidden) return
    const { sticks, buttons } = state
    const [x, y, rx, ry] = sticks
    const axes =
      Math.max(Math.abs(rx), Math.abs(ry)) > Math.max(Math.abs(x), Math.abs(y)) ? [rx, ry] : [x, y]
    const pad = {
      index: 0,
      mapping: 'standard',
      axes,
      buttons: buttons.map((pressed) => ({ pressed })),
    }
    const actions = readMenu([pad], performance.now())
    // Native pads send changes only. Use the same hold/repeat timing as couch mode.
    if (androidPad && (buttons.slice(12).some(Boolean) || axes.some((v) => Math.abs(v) > 0.55)))
      repeat = setTimeout(navigateMenu, 40)
    for (const action of actions) {
      if (!menu) break
      onPadMenu?.(action)
    }
  }
  let menu = false
  let waitForRelease = false
  function capturePad(enabled) {
    if (menu === enabled) return
    menu = enabled
    resetMenu()
    cancelView()
    releaseGamepad()
    waitForRelease = padHeld(androidPad || webPad)
  }
  function padHeld(state) {
    return (
      state.buttons.some(Boolean) ||
      state.triggers.some(Boolean) ||
      state.sticks.some((v) => Math.abs(v) > 0.35)
    )
  }
  function syncAndroidPad() {
    if (androidPad && !menu && !waitForRelease && streaming.value && !suspended && !document.hidden)
      syncGamepad(
        viewTimer
          ? { ...androidPad, buttons: androidPad.buttons.map((v, i) => i !== 8 && v) }
          : androidPad,
      )
  }
  function onAndroidPad(state) {
    if (state.reset) {
      onInputReset?.()
      releaseInputs()
      releaseGamepad()
      return
    }
    if (state.guide) {
      if (!suspended && !document.hidden) onPadMenu?.('guide')
      return
    }
    if (state.disconnected) {
      resetMenu()
      cancelView()
      if (androidPad) {
        androidPad = null
        waitForRelease = false
        onGamepadDisconnected()
      }
      return
    }
    if (!androidPad) onGamepadDisconnected()
    const before = androidPad || neutral
    androidPad = state
    controllerConnected.value = true
    controllerName.value = state.name
    if (suspended || document.hidden) return
    // Android may reserve Guide. Briefly defer only View so View + Menu
    // opens the overlay without changing the camera or pausing the game.
    if (state.buttons[8] && state.buttons[9] && !before.buttons[9] && (menu || viewTimer)) {
      cancelView()
      onPadMenu?.('guide')
      return
    }
    if (menu) return navigateMenu()
    if (waitForRelease && padHeld(state)) return
    waitForRelease = false
    if (onPadMenu && state.buttons[8] && !before.buttons[8] && !state.buttons[9]) {
      viewTimer = setTimeout(() => {
        viewTimer = undefined
        syncAndroidPad()
      }, 240)
    } else if (viewTimer && !state.buttons[8]) {
      cancelView()
      if (streaming.value) syncGamepad(before)
    }
    syncAndroidPad()
  }
  function onGamepadConnected({ gamepad }) {
    if (androidPad) return
    if (gamepadIndex !== null) return
    releaseGamepad()
    gamepadIndex = gamepad.index
    controllerConnected.value = true
    controllerName.value = gamepad.id || ''
    rawXbox =
      gamepad.mapping !== 'standard' &&
      gamepad.axes.length >= 6 &&
      /x-?box|045e/i.test(gamepad.id) &&
      gamepad.buttons.length <= 15
    startGamepadPolling()
  }

  function onGamepadDisconnected(event) {
    if (androidPad) return
    if (event?.gamepad && event.gamepad.index !== gamepadIndex) return
    releaseGamepad()
    gamepadIndex = null
    controllerConnected.value = false
    controllerName.value = ''
  }

  let webPad = neutral,
    guideHeld = false
  function pollGamepad() {
    gamepadRafId = requestAnimationFrame(pollGamepad)
    if (androidPad || suspended || document.hidden) return
    let pads
    try {
      pads = Array.from(navigator.getGamepads?.() || []).filter((p) => p?.connected)
    } catch {
      onGamepadDisconnected()
      return
    }
    let pad = pads.find((p) => p.index === gamepadIndex)
    if (!pad) {
      if (gamepadIndex !== null) onGamepadDisconnected()
      pad = pads[0]
      if (!pad) return
      onGamepadConnected({ gamepad: pad })
    }
    if (!streaming.value) return
    webPad = readGamepad(pad)
    const guide = !!pad.buttons[rawXbox ? 8 : 16]?.pressed
    if (guide && !guideHeld) onPadMenu?.('guide')
    guideHeld = guide
    if (waitForRelease) {
      waitForRelease = padHeld(webPad)
      return
    }
    if (menu) navigateMenu(webPad)
    else syncGamepad(webPad)
  }

  function startGamepadPolling() {
    if (gamepadRafId === null && typeof requestAnimationFrame === 'function') {
      gamepadRafId = requestAnimationFrame(pollGamepad)
    }
  }

  function suspendGamepad() {
    resetMenu()
    cancelView()
    releaseInputs()
    suspended = true
    if (androidPad) androidPad = neutral
    releaseGamepad()
  }
  function resumeGamepad() {
    suspended = false
  }
  function visibilityChanged() {
    if (document.hidden) suspendGamepad()
    else if (document.hasFocus()) resumeGamepad()
  }

  function stopGamepadPolling() {
    if (gamepadRafId !== null) {
      cancelAnimationFrame(gamepadRafId)
      gamepadRafId = null
    }
    onGamepadDisconnected()
  }

  function onMousemove(e) {
    if (!videoEl || suspended || !streaming.value) return
    if (pointerLocked) {
      sendInput({ type: 'mousemove', dx: e.movementX, dy: e.movementY })
    } else {
      // Compute the actual rendered video area within the element
      // (object-fit: contain means black bars may exist)
      const rect = videoEl.getBoundingClientRect()
      const vw = frameWidth || videoEl.videoWidth || 1920
      const vh = frameHeight || videoEl.videoHeight || 1080
      const videoAspect = vw / vh
      const elemAspect = rect.width / rect.height

      let renderW, renderH, offsetX, offsetY
      if (elemAspect > videoAspect) {
        // Pillarboxed (black bars on sides)
        renderH = rect.height
        renderW = rect.height * videoAspect
        offsetX = (rect.width - renderW) / 2
        offsetY = 0
      } else {
        // Letterboxed (black bars top/bottom)
        renderW = rect.width
        renderH = rect.width / videoAspect
        offsetX = 0
        offsetY = (rect.height - renderH) / 2
      }

      const relX = e.clientX - rect.left - offsetX
      const relY = e.clientY - rect.top - offsetY

      // Clamp to video area
      const x = Math.max(0, Math.min(vw, (relX / renderW) * vw))
      const y = Math.max(0, Math.min(vh, (relY / renderH) * vh))

      sendInput({ type: 'mouseabs', x: Math.round(x), y: Math.round(y), w: vw, h: vh })
    }
  }

  function onMousedown(e) {
    e.preventDefault()
    // Auto-capture pointer on first click for seamless mouse control
    if (!pointerLocked && videoEl && !document.pointerLockElement) {
      videoEl.requestPointerLock?.()
    }
    mouseButton(e.button, true)
  }
  function onMouseup(e) {
    if (!heldButtons.has(e.button)) return
    e.preventDefault()
    mouseButton(e.button, false)
  }
  function onContextmenu(e) {
    e.preventDefault()
  }
  function onWheel(e) {
    e.preventDefault()
    sendInput({ type: 'wheel', dx: e.deltaX, dy: e.deltaY })
  }
  function onPointerlockchange() {
    pointerLocked = document.pointerLockElement === videoEl
  }

  function sendResize(widthPx, heightPx) {
    if (ws?.readyState !== WebSocket.OPEN) return
    // H.264/H.265 encoders need even dimensions; server also rejects <64 or
    // huge values. Server has its own 8-px dead zone, but we guard here too
    // so we don't spam during drag.
    const w = Math.max(64, Math.min(7680, (widthPx + 1) & ~1))
    const h = Math.max(64, Math.min(4320, (heightPx + 1) & ~1))
    if (Math.abs(w - lastSentResize.w) <= 8 && Math.abs(h - lastSentResize.h) <= 8) return
    lastSentResize = { w, h }
    ws.send(JSON.stringify({ type: 'resize', width: w, height: h }))
  }

  // Deliberate, user-initiated re-match of the stream resolution to the
  // current container size. A server-side resize rebuilds the whole WebRTC
  // pipeline (encoder + full ICE renegotiation) and blanks the picture for a
  // few seconds, so — unlike the old automatic path — this only fires when
  // the user explicitly asks for it (toolbar button). Between requests the
  // <video> scales client-side (object-fit: contain), so window/fullscreen
  // changes stay instant.
  function applyResolution() {
    const target = streamContainerEl || videoEl
    if (!target) return
    const dpr = window.devicePixelRatio || 1
    const rect = target.getBoundingClientRect()
    if (rect.width < 1 || rect.height < 1) return
    sendResize(Math.round(rect.width * dpr), Math.round(rect.height * dpr))
  }

  function bindInput(video, container) {
    videoEl = video
    streamContainerEl = container
    document.addEventListener('keydown', onKeydown, true)
    document.addEventListener('keyup', onKeyup, true)
    document.addEventListener('pointerlockchange', onPointerlockchange)
    videoEl?.addEventListener('mousemove', onMousemove)
    videoEl?.addEventListener('mousedown', onMousedown)
    window.addEventListener('mouseup', onMouseup)
    videoEl?.addEventListener('contextmenu', onContextmenu)
    videoEl?.addEventListener('wheel', onWheel, { passive: false })
    suspended = document.hidden
    if (android) removePadListener = listenAndroidPad(onAndroidPad)
    window.addEventListener('blur', suspendGamepad)
    window.addEventListener('focus', resumeGamepad)
    document.addEventListener('visibilitychange', visibilityChanged)
    window.addEventListener('gamepadconnected', onGamepadConnected)
    window.addEventListener('gamepaddisconnected', onGamepadDisconnected)
    // A pad connected before the stream started fires no event, so pick it
    // up on the next frame.
    startGamepadPolling()

    // We deliberately do NOT auto-send a resize on every window / fullscreen
    // change: each server-side resize rebuilds the whole WebRTC pipeline
    // (encoder + full ICE renegotiation) and blanks the picture for seconds.
    // The stream keeps its launch resolution (set from the window size at
    // launch) and the <video> scales client-side, so window changes are
    // instant. The user re-matches native resolution on demand via
    // applyResolution() (toolbar button).
  }

  function unbindInput() {
    document.removeEventListener('keydown', onKeydown, true)
    document.removeEventListener('keyup', onKeyup, true)
    document.removeEventListener('pointerlockchange', onPointerlockchange)
    videoEl?.removeEventListener('mousemove', onMousemove)
    videoEl?.removeEventListener('mousedown', onMousedown)
    window.removeEventListener('mouseup', onMouseup)
    videoEl?.removeEventListener('contextmenu', onContextmenu)
    videoEl?.removeEventListener('wheel', onWheel)
    window.removeEventListener('blur', suspendGamepad)
    window.removeEventListener('focus', resumeGamepad)
    document.removeEventListener('visibilitychange', visibilityChanged)
    window.removeEventListener('gamepadconnected', onGamepadConnected)
    window.removeEventListener('gamepaddisconnected', onGamepadDisconnected)
    cancelView()
    resetMenu()
    removePadListener?.()
    androidPad = null
    stopGamepadPolling()
    lastSentResize = { w: 0, h: 0 }
  }

  // ── Controls ──
  function toggleFullscreen() {
    const el = streamContainerEl || videoEl
    if (!el) return
    document.fullscreenElement
      ? document.exitFullscreen()
      : (el.requestFullscreen?.() ?? el.webkitRequestFullscreen?.())
  }

  function togglePointerLock() {
    pointerLocked ? document.exitPointerLock() : videoEl?.requestPointerLock()
  }

  // Wait for the server's detached event before leaving. Older hosts
  // would otherwise destroy the game after the reconnect grace period.
  function keepGameActive() {
    if (!ws || ws.readyState !== WebSocket.OPEN) return false
    ws.send(JSON.stringify({ type: 'keep_active' }))
    return true
  }

  function closeTransport(keepFrame = false) {
    if (keepFrame && streaming.value) freezeVideo()
    clearTimeout(connectTimeout)
    releaseInputs()
    releaseGamepad()
    statsInterval.stop()
    resetVideo(keepFrame)
    const socket = ws
    ws = null
    if (socket && socket.readyState <= WebSocket.OPEN) socket.close()
    pc?.close()
    pc = null
    dataChannel = null
    remoteDescriptionSet = false
    pendingCandidates = []
    if (videoEl) videoEl.srcObject = null
    streaming.value = false
    document.exitPointerLock?.()
  }

  async function stopStream(keepStatus = false) {
    resumeSession = null
    clearTimeout(reconnectTimer)
    reconnectAttempts = 0
    closeTransport()
    if (!keepStatus) setStatus('idle', 'Ready')
  }

  // ── Stats ──
  let videoBytes = 0
  let decodedFrames = 0
  let measuredSeconds = 0
  let lastBytes = 0
  let lastTime = 0

  // Lifecycle-safe 1s stats poller; useInterval registers its own
  // onBeforeUnmount cleanup so the timer can't leak on unmount.
  let lastDecodeTime
  let lastFrames = null
  let lastPackets,
    lastLost,
    lastFrameTime,
    cooldown = 0,
    healthy = 0,
    bad = 0,
    target
  function tune() {
    if (!quality || (!nativeQuality && ws?.readyState !== WebSocket.OPEN)) return
    const { fps } = quality.value
    target ??= quality.value.bitrate
    const bitrate = Math.round(target * 1000)
    if (nativeQuality) return nativeQuality({ bitrate, fps })
    ws.send(JSON.stringify({ type: 'quality', bitrate, fps }))
  }
  function applyQuality() {
    if (quality?.value.rumble === false || quality?.value.rumbleStrength === 0) stopRumble()
    target = undefined
    healthy = bad = cooldown = 0
    tune()
  }
  function sampleNativeStats(info) {
    if (!quality || !Number.isFinite(info?.packets_received)) return
    target ??= quality.value.bitrate
    const loss = sampleVideo(
      {
        packetsReceived: info.packets_received,
        packetsLost: info.packets_lost,
        framesDecoded: info.frames,
      },
      performance.now(),
    )
    lastFrames = info.frames ?? null
    stats.value = { ...stats.value, loss, target }
  }
  let lastKeyframe = -Infinity
  function requestKeyframe(now) {
    if (now - lastKeyframe < 2000 || ws?.readyState !== WebSocket.OPEN) return
    lastKeyframe = now
    ws.send(JSON.stringify({ type: 'keyframe' }))
  }
  function sampleVideo(report, now) {
    const progressing =
      report.framesDecoded == null || lastFrames == null || report.framesDecoded > lastFrames
    if (document.hidden || progressing) lastFrameTime = now
    const received = report.packetsReceived
    const lost = report.packetsLost || 0
    if (
      !Number.isFinite(received) ||
      lastPackets == null ||
      received < lastPackets ||
      lost < lastLost
    ) {
      lastPackets = received
      lastLost = lost
      bad = healthy = cooldown = 0
      return 0
    }
    const missing = Math.max(0, lost - lastLost)
    const total = received - lastPackets + missing
    lastPackets = received
    lastLost = lost
    const loss = total > 0 ? (100 * missing) / total : 0
    if (total < 30) {
      bad = healthy = 0
      return loss
    }
    if (quality?.value.adaptive) {
      bad = loss >= 2 ? bad + 1 : 0
      // An encoder still sending packets while the decoder is frozen
      // is not evidence that the bitrate can increase.
      healthy = loss < 0.5 && progressing ? healthy + 1 : 0
      const ceiling = quality.value.bitrate
      const severe = loss >= 10
      // Allow two reports for the encoder and in-flight packets to catch up.
      const reducing = cooldown === 0 && (severe || bad >= 2)
      if (cooldown > 0) cooldown--
      const recovering = target < ceiling * 0.75
      if (reducing || healthy >= (recovering ? 6 : 12)) {
        if (reducing) cooldown = 2
        const next = reducing
          ? Math.max(Math.min(3, ceiling), Math.round(target * (severe ? 0.6 : 0.75)))
          : Math.min(
              ceiling,
              target +
                Math.max(
                  1,
                  recovering ? Math.ceil((ceiling - target) / 4) : Math.round(ceiling * 0.05),
                ),
            )
        bad = healthy = 0
        if (next !== target) {
          target = next
          tune()
        }
        if (reducing && !nativeQuality) requestKeyframe(now)
      }
    }
    return loss
  }
  const statsInterval = useInterval(async () => {
    if (!pc) return
    try {
      const current = pc
      const s = await current.getStats()
      if (pc !== current) return
      let rtt = 0
      let jitter = 0
      let packetsLost = 0

      s.forEach((report) => {
        if (report.type === 'inbound-rtp' && (report.kind ?? report.mediaType) === 'video') {
          const now = performance.now()
          const dt = (now - lastTime) / 1000
          const bytes = report.bytesReceived || 0
          const bps = dt > 0 && bytes >= lastBytes ? ((bytes - lastBytes) * 8) / dt : 0
          videoBytes += bytes >= lastBytes ? bytes - lastBytes : bytes
          lastBytes = bytes
          lastTime = now
          jitter = report.jitter || 0
          packetsLost = report.packetsLost || 0

          const res = report.frameWidth
            ? `${report.frameWidth}x${report.frameHeight}`
            : videoEl
              ? `${videoEl.videoWidth}x${videoEl.videoHeight}`
              : ''
          const decodeTime =
            lastFrames != null &&
            report.framesDecoded > lastFrames &&
            report.totalDecodeTime >= lastDecodeTime
              ? (
                  ((report.totalDecodeTime - lastDecodeTime) * 1000) /
                  (report.framesDecoded - lastFrames)
                ).toFixed(1)
              : 0
          lastDecodeTime = report.totalDecodeTime

          const loss = sampleVideo(report, now)
          const frames = report.framesDecoded
          const measured =
            lastFrames != null && frames >= lastFrames && dt > 0
              ? Math.round((frames - lastFrames) / dt)
              : 0
          if (lastFrames != null && frames >= lastFrames && dt > 0) {
            decodedFrames += frames - lastFrames
            measuredSeconds += dt
          }
          lastFrames = frames ?? null
          stats.value = {
            mbps: (bps / 1e6).toFixed(1),
            fps: report.framesPerSecond ?? measured,
            frames: report.framesDecoded || 0,
            rtt,
            jitter: (jitter * 1000).toFixed(0),
            packetsLost,
            loss,
            target,
            averageFps: measuredSeconds ? Math.round(decodedFrames / measuredSeconds) : null,
            videoBytes,
            powerSave: s.powerSave,
            hot: s.hot,
            cellular: s.cellular,
            battery: s.battery,
            phone: s.phone,
            charging: s.charging,
            needsAccess: s.needsAccess,
            resolution: res,
            codec: s.get(report.codecId)?.mimeType?.replace('video/', '') || '',
            decoder: (nativeVideo ? 'Android · ' : '') + (report.decoderImplementation || ''),
            decodeTime,
          }
        }

        if (report.type === 'candidate-pair' && report.state === 'succeeded') {
          rtt = report.currentRoundTripTime ? (report.currentRoundTripTime * 1000).toFixed(0) : 0
          stats.value.rtt = rtt
        }
      })
      if (document.hidden) lastFrameTime = performance.now()
      const stall = performance.now() - lastFrameTime
      if (streaming.value && stall > 8000) transportLost()
      else if (stall > 1500) requestKeyframe(performance.now())
    } catch (e) {
      // Stats collection is best-effort; failures are non-fatal
      logger.debug('WebRTC stats poll failed', e)
    }
  }, 1000)

  function startStats() {
    clearTimeout(connectTimeout)
    if (reconnectAttempts) stats.value = { ...stats.value, mbps: '—', fps: 0, rtt: 0 }
    reconnectAttempts = 0
    statsInterval.stop()
    lastBytes = 0
    lastDecodeTime = undefined
    lastFrames = null
    lastKeyframe = -Infinity
    lastPackets = lastLost = undefined
    lastFrameTime = lastTime = performance.now()
    applyQuality()
    statsInterval.start()
  }

  onUnmounted(() => {
    unbindInput()
    stopStream()
  })

  return {
    status,
    statusText,
    streaming,
    controllerConnected,
    controllerName,
    stats,
    launchApp,
    connectWebSocket,
    retryConnection,
    keepGameActive,
    capturePad,
    navigateMenu,
    suspendGamepad,
    resumeGamepad,
    setGameVolume,
    touchGamepad,
    key,
    mouseButton,
    moveMouse,
    bindInput,
    unbindInput,
    applyResolution,
    applyQuality,
    sampleNativeStats,
    sendResize,
    toggleFullscreen,
    togglePointerLock,
    stopStream,
  }
}
