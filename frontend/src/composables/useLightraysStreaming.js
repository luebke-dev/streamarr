import { ref, onUnmounted } from 'vue'
import {
  androidGamePeer,
  androidRumble,
  listenAndroidPad,
} from 'src/services/nativePlayerCapacitor'
import { logger } from 'src/utils/logger'
import { getServerUrl } from 'src/utils/authStorage'
import { useInterval } from 'src/composables/useInterval'

// An accepted answer cannot be replaced without a new offer. Give a retry
// the WebView path if Android failed to deliver the first frame.
let retryInWebView = false

/** Shared signalling, statistics and input for Lightrays sessions. */
export function useLightraysStreaming({ android = false, renewTicket } = {}) {
  // ── Reactive state ──
  const status = ref('idle') // idle | pending | connected | streaming | error
  const statusText = ref('')
  const streaming = ref(false)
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
  function transportLost() {
    if (!ws || status.value === 'error') return
    if ((!streaming.value && !reconnectAttempts) || reconnectAttempts >= 2) {
      setStatus('error', 'Disconnected')
      return
    }
    const resume = resumeSession
    closeTransport()
    setStatus('reconnecting', 'Reconnecting…')
    // LightRays retains the running compositor during a short disconnect.
    // Reuse only this session's ticket. Never issue another launch POST.
    const deadline = Date.now() + 24000
    function whenOnline() {
      if (resume !== resumeSession) return
      if (Date.now() > deadline) {
        setStatus('error', 'Disconnected')
        return
      }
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
          refreshed = (await renewTicket(sid)) || ticket
        } catch (error) {
          if ([401, 403, 404].includes(error.response?.status)) {
            if (resume === resumeSession) setStatus('error', 'Disconnected')
            return
          }
          // A transient network failure may still leave a valid ticket.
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
          if (!remoteDescriptionSet) setStatus('error', 'Stream negotiation failed')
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
    if (msg.type === 'rumble') {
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
      setStatus('error', msg.error)
    }
  }

  // ── WebRTC ──
  let nativeVideo = false,
    frameWidth = 0,
    frameHeight = 0
  let frameTimeout
  function resetVideo() {
    frameWidth = frameHeight = 0
    clearTimeout(frameTimeout)
    if (nativeVideo) document.body.classList.remove('streamarr-native-video')
    nativeVideo = false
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
        nativeVideo = true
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
      answer = await peer.answer(sdp, iceServers)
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
    resetVideo()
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
      streaming.value = true
      setStatus('streaming', 'Streaming')
      syncAndroidPad()
      videoEl.muted = false
      videoEl.play().catch((e) => logger.debug('Autoplay prevented:', e.message))
      startStats()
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
    if (dataChannel?.readyState === 'open') return dataChannel
    return ws?.readyState === WebSocket.OPEN ? ws : null
  }

  function sendInput(msg) {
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
    if (e.ctrlKey && e.key === 'm') return
    e.preventDefault()
    e.stopPropagation()
    key(e.code, true)
  }

  function onKeyup(e) {
    if (!streaming.value) return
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

  function stopRumble() {
    const actuator = vibrating
    vibrating = null
    if (!actuator) return
    try {
      actuator.reset?.()?.catch?.(() => {})
    } catch {
      // The controller may already have disconnected.
    }
  }

  function rumble({ player, low, high, duration }) {
    if (player !== 0 || !streaming.value || suspended || (!androidPad && gamepadIndex === null))
      return
    if (![low, high, duration].every(Number.isFinite)) return
    if (duration <= 0 || (low <= 0 && high <= 0)) return stopRumble()
    const strength = (n) => Math.min(1, Math.max(0, n / 65535))
    if (androidPad) {
      vibrating = { reset: () => androidRumble(0, 0) }
      return androidRumble(
        Math.ceil(strength(Math.max(low, high)) * 255),
        Math.min(5000, Math.round(duration)),
      )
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
  function syncAndroidPad() {
    if (androidPad && streaming.value && !suspended && !document.hidden) syncGamepad(androidPad)
  }
  function onAndroidPad(state) {
    if (state.disconnected) {
      if (androidPad) {
        androidPad = null
        onGamepadDisconnected()
      }
      return
    }
    if (suspended || document.hidden) return
    if (!androidPad) onGamepadDisconnected()
    androidPad = state
    controllerConnected.value = true
    controllerName.value = state.name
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
    if (streaming.value) syncGamepad(readGamepad(pad))
  }

  function startGamepadPolling() {
    if (gamepadRafId === null && typeof requestAnimationFrame === 'function') {
      gamepadRafId = requestAnimationFrame(pollGamepad)
    }
  }

  function suspendGamepad() {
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

  function closeTransport() {
    clearTimeout(connectTimeout)
    releaseInputs()
    releaseGamepad()
    statsInterval.stop()
    resetVideo()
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
  let lastBytes = 0
  let lastTime = 0

  // Lifecycle-safe 1s stats poller; useInterval registers its own
  // onBeforeUnmount cleanup so the timer can't leak on unmount.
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
          const bps = dt > 0 ? ((bytes - lastBytes) * 8) / dt : 0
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
            report.totalDecodeTime && report.framesDecoded
              ? ((report.totalDecodeTime / report.framesDecoded) * 1000).toFixed(1)
              : 0

          stats.value = {
            mbps: (bps / 1e6).toFixed(1),
            fps: report.framesPerSecond || 0,
            frames: report.framesDecoded || 0,
            rtt,
            jitter: (jitter * 1000).toFixed(0),
            packetsLost,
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
    } catch (e) {
      // Stats collection is best-effort; failures are non-fatal
      logger.debug('WebRTC stats poll failed', e)
    }
  }, 1000)

  function startStats() {
    clearTimeout(connectTimeout)
    reconnectAttempts = 0
    statsInterval.stop()
    lastBytes = 0
    lastTime = performance.now()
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
    touchGamepad,
    key,
    mouseButton,
    moveMouse,
    bindInput,
    unbindInput,
    applyResolution,
    toggleFullscreen,
    togglePointerLock,
    stopStream,
  }
}
