import { adaptVideo, scales } from 'src/utils/gameAdaptation'
import { resolveWebSocketUrl } from 'src/utils/gameSocket'
import { ref, onUnmounted, watch } from 'vue'
import {
  androidGamePeer,
  androidRumble,
  setWebGameReady,
  listenAndroidPad,
} from 'src/services/nativePlayerCapacitor'
import { logger } from 'src/utils/logger'
import { isLinkUrl, refreshGameRoute } from 'src/services/linkRouting'
import { gameStartRate, matchGameDisplay } from 'src/utils/gamePreferences'
import { gameTransport, counterDelay } from 'src/utils/gameDiagnostics'
import { getServerUrl } from 'src/utils/authStorage'
import { padReader } from 'src/utils/tvNavigation'
import { padButtonNames } from 'src/utils/touchActions'
import { useInterval } from 'src/composables/useInterval'

// An accepted answer cannot be replaced without a new offer. Give a retry
// the WebView path if Android failed to deliver the first frame.
let retryInWebView = false

/** Shared signalling, statistics and input for Lightrays sessions. */
export function useLightraysStreaming({
  android = false,
  idleLimits,
  onDetached,
  onInputReset,
  inputBlocked = () => false,
  onPadMenu,
  quality,
  rumbleEnabled = true,
  phoneRumble,
  renewTicket,
  attached = false,
  nativeInput,
  nativeMouse,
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

  let resumeSession, reconnectTimer, connectTimeout, resumeWhenVisible
  let parkingSocket, leavingSocket
  let reconnectAttempts = 0
  let renewal = 0
  let switching = false
  let outgoing, gapMs, candidateTimer
  let lastLan,
    recoveringLan = false
  function retireOutgoing() {
    if (!outgoing) return
    const { socket, peer } = outgoing
    outgoing = undefined
    if (socket.readyState <= WebSocket.OPEN) socket.close()
    peer.close()
  }
  function preferWifi() {
    return (
      android &&
      !remotePath &&
      quality?.value.link?.network === 'wifi' &&
      !quality.value.link.ethernet
    )
  }
  let codecs = []
  let timing, timingAt
  let gccMbps, gccAt, displayFps, lastReport
  const estimate = () => (performance.now() - gccAt < 4000 ? gccMbps : undefined)
  function startupRate() {
    if (!quality?.value.adaptive) return quality?.value.bitrate
    const hint = gameStartRate(quality.value.link, remotePath)
    return Math.min(hint ?? Infinity, quality.value.bitrate)
  }
  function renegotiate() {
    if (android && resumeSession && renewTicket && !switching) changeTransport()
  }
  let networkChange = 0
  let originChangedAt = -Infinity
  async function handoff(transport) {
    if (!android || !resumeSession || !renewTicket || leavingSocket) return
    const id = ++networkChange
    const before = renewal
    const origin = getServerUrl()
    await refreshGameRoute(transport)
    // The origin watcher owns LAN ↔ Link. A different network with the
    // same origin still needs new ICE candidates and current TURN credentials.
    if (
      id !== networkChange ||
      before !== renewal ||
      origin !== getServerUrl() ||
      // WebView can report the new route before Android delivers onAvailable.
      performance.now() - originChangedAt < 1500 ||
      !resumeSession ||
      leavingSocket ||
      status.value === 'error'
    )
      return
    if (document.hidden) resumeWhenVisible = changeTransport
    else changeTransport()
  }
  let offeredCodec
  function changeTransport() {
    resumeWhenVisible = undefined
    clearTimeout(reconnectTimer)
    clearTimeout(connectTimeout)
    switching = true
    reconnectAttempts = 1
    if (!streaming.value) setStatus('reconnecting', 'Reconnecting…')
    void resumeSession()
  }
  function retryCodec() {
    const index = codecs.indexOf(offeredCodec)
    if (switching || !resumeSession || !renewTicket || index < 0 || offeredCodec === 'h264')
      return false
    codecs = codecs.slice(index + 1)
    closeTransport(true)
    changeTransport()
    return true
  }
  const instance = android ? globalThis.crypto?.randomUUID?.() : null
  if (android)
    watch(
      () => getServerUrl(),
      () => {
        if (!resumeSession || !renewTicket || leavingSocket || status.value === 'error') return
        originChangedAt = performance.now()
        if (document.hidden) {
          resumeWhenVisible = changeTransport
          return
        }
        // Acquire the next ticket while the current peer is still rendering.
        changeTransport()
      },
    )
  // Retries always use the existing session. Leave media mounted even if
  // automatic recovery times out so the user can retry or leave explicitly.
  function interrupted() {
    resumeWhenVisible = undefined
    switching = false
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
    if (switching) {
      closeTransport(true)
      setStatus('reconnecting', 'Reconnecting…')
      return
    }
    if (reconnectAttempts >= 2) return interrupted()
    if (!streaming.value && !reconnectAttempts && !(android && renewTicket && resumeSession)) {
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
      // PiP can be visible without focus. A fully hidden Android WebView
      // can freeze timers, so resume from visibilitychange with a fresh ticket.
      if (android && document.hidden) {
        resumeWhenVisible = whenOnline
        return
      }
      if (document.hidden || navigator.onLine === false) {
        if (Date.now() > deadline) return interrupted()
        reconnectTimer = setTimeout(whenOnline, 500)
        return
      }
      resume()
    }
    reconnectTimer = setTimeout(whenOnline, ++reconnectAttempts * 3000)
  }
  function connectWebSocket(sid, ticket, iceServersConfig, websocketUrl, supported) {
    resumeWhenVisible = undefined
    if (supported) codecs = [...new Set([...supported, 'h264'])]
    offeredCodec = codecs[0]
    if (iceServersConfig && iceServersConfig.length > 0) {
      iceServers = iceServersConfig
    }
    remotePath = isLinkUrl(getServerUrl() || location.origin)
    recoveringLan = !!(
      reconnectAttempts &&
      preferWifi() &&
      lastLan &&
      performance.now() - lastLan.at < 900000 &&
      !quality.value.saving
    )
    timing = timingAt = undefined
    gccAt = gccMbps = displayFps = undefined
    target = startupRate()
    scaleIndex = 0
    targetFps = quality?.value.fps
    let url = resolveWebSocketUrl(websocketUrl, sid, android)
    if (android && ticket && (instance || codecs.length)) {
      const endpoint = new URL(url)
      endpoint.searchParams.set('motion', 'true')
      if (instance) endpoint.searchParams.set('instance', instance)
      if (outgoing) endpoint.searchParams.set('handoff', 'true')
      if (preferWifi() && reconnectAttempts < 2) endpoint.searchParams.set('prefer_lan', 'true')
      if (quality?.value.adaptive) endpoint.searchParams.set('gcc', 'true')
      if (target > 0) endpoint.searchParams.set('start_kbps', String(Math.round(target * 1000)))
      if (codecs.length) endpoint.searchParams.set('codecs', codecs.join(','))
      url = endpoint.href
    }
    const protocols = ticket ? ['lightrays', ticket] : ['lightrays']
    const socket = new WebSocket(url, protocols)
    ws = socket
    resumeSession = async function resume() {
      const current = ++renewal
      let refreshed = ticket
      if (ticket && renewTicket) {
        try {
          const renewed = await renewTicket(sid)
          if (current !== renewal || resume !== resumeSession) return
          refreshed = typeof renewed === 'string' ? renewed : renewed?.ws_ticket
          if (Array.isArray(renewed?.ice_servers)) {
            iceServersConfig = renewed.ice_servers
            iceServers = iceServersConfig
          }
          if (!refreshed) throw new Error('Empty game ticket')
        } catch (error) {
          if (current !== renewal || resume !== resumeSession) return
          if ([401, 403, 404].includes(error.response?.status)) {
            if (resume === resumeSession) interrupted()
            return
          }
          // Never replay a takeover ticket. A fresh join must preserve
          // connections established while this client was offline.
          if (attached || android) {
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
      if (resume !== resumeSession) return
      switching = false
      if (ws) {
        // Keep only the old media path alive. Input and signalling transfer
        // once, and late events from that socket fail the identity guards.
        closeTransport(
          true,
          !!(android && instance && nativeVideo && pc?.id && refreshed && !parkingSocket),
        )
        setStatus('reconnecting', 'Reconnecting…')
      }
      connectWebSocket(sid, refreshed, iceServersConfig, websocketUrl)
    }
    if (reconnectAttempts)
      connectTimeout = setTimeout(() => {
        // This timeout also covers the WebSocket handshake. No information
        // about decoder compatibility is available at this stage.
        if (socket === ws && !streaming.value) transportLost()
      }, 8000)

    ws.onopen = () => {
      if (socket === ws && idleLimits) {
        socket.send(
          JSON.stringify({
            type: 'idle_limits',
            game_minutes: idleLimits.gameMinutes,
            twitch_minutes: idleLimits.twitchMinutes,
          }),
        )
      }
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

  async function processMessage(event) {
    const msg = JSON.parse(event.data)
    if (msg.type === 'detached') {
      if (parkingSocket === ws) {
        closeTransport(true)
        setStatus('reconnecting', 'Reconnecting…')
        if (document.hidden) resumeWhenVisible = changeTransport
        else changeTransport()
        return
      }
      await stopStream()
      onDetached?.()
    } else if (msg.type === 'timing') {
      const ms = (n) => (Number.isFinite(n) && n >= 0 ? n : null)
      timing = { captureMs: ms(msg.capture_ms), encodeMs: ms(msg.encode_ms), rtcpRtt: ms(msg.rtt_ms) }
      timingAt = performance.now()
    } else if (msg.type === 'rumble') {
      rumble(msg)
    } else if (msg.type === 'bandwidth' && android) {
      bandwidth(msg.kbps)
    } else if (msg.type === 'offer') {
      const codec = /^a=rtpmap:\d+ (AV1|H265|H264)\//im.exec(msg.sdp)?.[1]?.toLowerCase()
      offeredCodec = codec === 'h265' ? 'hevc' : codec
      // Tune before answering. A congested relay may otherwise never deliver
      // the first frame that starts the adaptive stats loop.
      if ((remotePath || quality?.value.link) && quality?.value.adaptive) {
        target = startupRate()
        tune()
      }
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
    } else if (
      (msg.type === 'pipeline_error' || msg.error === 'WebRTC start failed') &&
      retryCodec()
    ) {
      return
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
    let forwarding = false
    const wifi = preferWifi() && reconnectAttempts < 2
    function forwardCandidates() {
      if (peer !== pc || socket !== ws || socket.readyState !== WebSocket.OPEN) return
      forwarding = true
      if (wifi)
        candidates.sort(
          (a, b) => Number(a.includes(' typ relay ')) - Number(b.includes(' typ relay ')),
        )
      for (const ice of candidates.splice(0)) socket.send(ice)
    }
    const peer = androidGamePeer((event) => {
      if (peer !== pc || socket !== ws) return
      if (event.type === 'ice') {
        const ice = JSON.stringify({
          type: 'ice',
          candidate: event.candidate,
          sdpMLineIndex: event.sdpMLineIndex,
        })
        if (!forwarding) candidates.push(ice)
        else if (socket.readyState === WebSocket.OPEN) socket.send(ice)
      } else if (event.type === 'size') {
        frameWidth = event.width
        frameHeight = event.height
      } else if (event.type === 'frame') {
        clearTimeout(frameTimeout)
        if (!nativeVideo) {
          if (reconnectAttempts && Number.isFinite(event.gapMs)) gapMs = Math.round(event.gapMs)
          ws?.send(JSON.stringify({ type: 'ready' }))
          retireOutgoing()
        }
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
              sendPad(messages, eventTime) {
                // A single bridge call per controller event, without waiting
                // for a timer or merging separate press and release events.
                const fallback = (sent = 0) => {
                  if (peer !== pc || socket.readyState !== WebSocket.OPEN) return
                  for (const message of messages.slice(sent)) socket.send(message)
                }
                peer.sendPad(messages, eventTime).then(
                  (result) => fallback(result?.sent),
                  () => fallback(),
                )
              },
              send(message) {
                peer.send(message).catch(() => {
                  if (peer === pc && socket.readyState === WebSocket.OPEN) socket.send(message)
                })
              },
            }
          : null
        syncAndroidPad()
      } else if (event.type === 'failed') {
        // GamePeer emits this for ICE failure, including before the first frame.
        logger.debug('Lightrays ICE failed', offeredCodec)
        transportLost()
      }
    })
    if (!peer) return false
    pc = peer
    // Native answer() has its own deadline. A slow socket must not consume
    // the time allowed for SDP negotiation or receiving the first video frame.
    clearTimeout(connectTimeout)
    let answer
    let rejected = false
    try {
      answer = await peer.answer(
        sdp,
        iceServers,
        gameVolume,
        quality?.value.sourceFps,
        quality?.value.framePacing,
        { preferWifi: wifi, previousId: outgoing?.peer.id },
      )
      rejected = /^m=video 0 /m.test(answer.sdp)
      if (!answer.sdp || rejected) throw new Error('Video rejected')
    } catch (error) {
      if (peer !== pc || socket !== ws) return true
      if (rejected && retryCodec()) return true
      if (!rejected && reconnectAttempts) {
        transportLost()
        return true
      }
      peer.close()
      pc = null
      logger.debug('Using WebView WebRTC', error)
      return false
    }
    if (peer !== pc || socket.readyState !== WebSocket.OPEN) return true
    remoteDescriptionSet = true
    socket.send(JSON.stringify({ type: 'answer', sdp: answer.sdp }))
    // Let Android probe the published host first. When libnice starts
    // reverse checks immediately, an unreachable pair can delay nomination
    // by seconds. Gather in parallel and always flush the full candidate set.
    if (wifi) candidateTimer = setTimeout(forwardCandidates, 150)
    else forwardCandidates()
    frameTimeout = setTimeout(
      async () => {
        if (peer !== pc || socket !== ws || nativeVideo) return
        if (renewTicket) {
          // A timeout without complete video frames points to transport trouble.
          // Only demote a codec if media reached the decoder and it produced nothing.
          let video
          let timer
          try {
            const report = await Promise.race([
              peer.getStats(),
              new Promise((resolve) => {
                timer = setTimeout(resolve, 1000)
              }),
            ])
            video =
              report &&
              [...report.values()].find(
                (row) => row.type === 'inbound-rtp' && (row.kind ?? row.mediaType) === 'video',
              )
          } catch (error) {
            logger.debug('First frame stats unavailable', error)
          } finally {
            clearTimeout(timer)
          }
          if (peer !== pc || socket !== ws || nativeVideo) return
          if (!(video?.framesReceived > 0 && video.framesDecoded === 0)) {
            transportLost()
            return
          }
          if (retryCodec()) return
        }
        retryInWebView = true
        setStatus('error', 'noVideoReceived')
      },
      offeredCodec && offeredCodec !== 'h264' ? 8000 : 20000,
    )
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
          retireOutgoing()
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

  function sendInput(msg, transport = inputTransport()) {
    if (nativeInput) return nativeInput(msg)
    if (transport && (transport.readyState === 'open' || transport.readyState === WebSocket.OPEN))
      transport.send(JSON.stringify(msg))
  }

  // Releases must use the original input path and button mapping, even if
  // settings or focus change between press and release.
  const heldKeys = new Map()
  const heldButtons = new Map()
  function keyboardMouseBlocked() {
    return suspended || document.hidden || inputBlocked()
  }
  function key(code, pressed, physical = false) {
    if (!code || !streaming.value || (pressed && keyboardMouseBlocked())) return
    if (pressed) {
      if (heldKeys.has(code)) return
      heldKeys.set(code, physical)
    } else {
      physical = heldKeys.get(code)
      if (!heldKeys.delete(code)) return
    }
    if (physical && nativeInput) return nativeInput({ type: 'key', code, pressed }, true)
    sendInput({ type: 'key', code, pressed })
  }
  function mouseButton(button, pressed) {
    if (!streaming.value || (pressed && keyboardMouseBlocked())) return
    let mapped = heldButtons.get(button)
    if (pressed) {
      if (mapped !== undefined) return
      mapped = nativeMouse?.().swapMouse && (button === 0 || button === 2) ? 2 - button : button
      heldButtons.set(button, mapped)
    } else if (!heldButtons.delete(button)) return
    sendInput({ type: 'mousebutton', button: mapped, pressed })
  }
  function moveMouse(dx, dy) {
    if (streaming.value && !keyboardMouseBlocked()) sendInput({ type: 'mousemove', dx, dy })
  }
  function releaseInputs() {
    for (const code of heldKeys.keys()) key(code, false)
    for (const button of heldButtons.keys()) mouseButton(button, false)
    heldKeys.clear()
    heldButtons.clear()
  }
  // Prefer physical positions. Some WebKitGTK layouts only supply the
  // printable key or a legacy virtual key code.
  function physicalKey(e) {
    if (e.code && e.code !== 'Unidentified') return e.code
    if (/^[a-z]$/i.test(e.key)) return 'Key' + e.key.toUpperCase()
    if (/^[0-9]$/.test(e.key)) return 'Digit' + e.key
    if (e.keyCode >= 65 && e.keyCode <= 90) return 'Key' + String.fromCharCode(e.keyCode)
    return e.key === ' ' ? 'Space' : ''
  }
  function onKeydown(e) {
    if (!streaming.value || e.defaultPrevented || document.hidden || inputBlocked()) return
    if (e.target?.closest?.('.video-picker, .exit-card, input, textarea, [contenteditable=true]'))
      return
    if (!nativeInput && e.ctrlKey && e.key === 'm') return
    const code = physicalKey(e)
    if (!code) return
    if (nativeInput && suspended && document.hasFocus() && !videoEl?.closest('[inert]'))
      resumeGamepad()
    if (suspended) return
    e.preventDefault()
    e.stopPropagation()
    if (!heldKeys.has(code)) key(code, true, true)
  }

  function onKeyup(e) {
    const code = physicalKey(e)
    if (!streaming.value || !heldKeys.has(code)) return
    e.preventDefault()
    e.stopPropagation()
    key(code, false, true)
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
    const messages = transport.sendPad ? [] : null
    const send = messages ? (msg) => messages.push(JSON.stringify(msg)) : sendInput
    state.buttons.forEach((pressed, index) => {
      if (previous?.buttons[index] !== pressed) send({ type: 'gamepadbutton', index, pressed })
    })
    state.triggers.forEach((value, index) => {
      if (previous?.triggers[index] !== value) send({ type: 'gamepadtrigger', index, value })
    })
    const sticks = state.sticks.map((value, index) => {
      const last = previous?.sticks[index]
      if (last === value || (value !== 0 && Math.abs(last - value) < GAMEPAD_AXIS_EPSILON))
        return last
      send({ type: 'gamepadaxis', stick: index < 2 ? 0 : 1, axis: index % 2, value })
      return value
    })
    if (messages?.length) transport.sendPad(messages, state.eventTime)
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
    releaseGesture()
    stopRumble()
    if (previous) syncGamepad(neutral)
    previous = null
    gamepadTransport = null
  }

  // Use the original channel for release. Local input may have taken over
  // during the gesture. Restore it even when the assistant disconnected.
  let gesture = null
  function releaseGesture() {
    if (!gesture) return
    const { timer, events, transport } = gesture
    gesture = null
    clearTimeout(timer)
    const local = gamepadTransport === transport ? previous : null
    for (const event of events.reverse()) {
      if (event.type === 'gamepadbutton') {
        if (!local?.buttons[event.index]) sendInput({ ...event, pressed: false }, transport)
      } else {
        const value = local?.sticks[event.stick * 2 + event.axis] ?? 0
        sendInput({ ...event, value }, transport)
      }
    }
  }
  function sendGameInput({ buttons = [], left_stick, right_stick, duration_ms: duration }) {
    if (!streaming.value || keyboardMouseBlocked() || menu || gesture || !document.hasFocus()) return
    if (!Number.isInteger(duration) || duration < 50 || duration > 300) return
    if (!Array.isArray(buttons) || buttons.length > 4 || new Set(buttons).size !== buttons.length) return
    const transport = inputTransport()
    if (!transport) return
    const events = []
    for (const name of buttons) {
      const index = padButtonNames.indexOf(name)
      if (index < 0 || previous?.buttons[index]) return
      events.push({ type: 'gamepadbutton', index, pressed: true })
    }
    for (const [stick, axes] of [left_stick, right_stick].entries()) {
      if (!axes) continue
      for (const [axis, value] of [axes.x ?? 0, axes.y ?? 0].entries()) {
        if (!Number.isFinite(value) || Math.abs(value) > 1) return
        if (value) events.push({ type: 'gamepadaxis', stick, axis, value })
      }
    }
    if (!events.length) return
    gesture = { transport, events, timer: setTimeout(releaseGesture, duration) }
    for (const event of events) sendInput(event, transport)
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
    if (nativeInput) return
    if (gamepadRafId === null && typeof requestAnimationFrame === 'function') {
      gamepadRafId = requestAnimationFrame(pollGamepad)
    }
  }

  function resetControls() {
    resetMenu()
    cancelView()
    releaseInputs()
    if (androidPad) androidPad = neutral
    releaseGamepad()
  }
  function suspendGamepad() {
    resetControls()
    suspended = true
  }
  function resumeGamepad() {
    // Refocusing a window must not return control to the game behind a dialog.
    suspended = document.hidden || (inputBlocked() && !menu)
  }
  function visibilityChanged() {
    if (document.hidden) {
      suspendGamepad()
      // Visible Android PiP keeps streaming. When the WebView really goes
      // away, park only this peer before Android can freeze its socket.
      if (
        android &&
        nativeVideo &&
        streaming.value &&
        renewTicket &&
        !switching &&
        !parkingSocket &&
        !leavingSocket &&
        keepGameActive(true)
      )
        parkingSocket = ws
    } else {
      if (document.hasFocus()) resumeGamepad()
      const resume = resumeWhenVisible
      resumeWhenVisible = undefined
      resume?.()
    }
  }

  function stopGamepadPolling() {
    if (gamepadRafId !== null) {
      cancelAnimationFrame(gamepadRafId)
      gamepadRafId = null
    }
    onGamepadDisconnected()
  }

  function onMousemove(e) {
    if (!videoEl || keyboardMouseBlocked() || !streaming.value) return
    const settings = nativeMouse?.()
    // Wayland delivers raw deltas directly to the native stream worker.
    if (settings?.captured === false || settings?.relativeCaptured) return
    if (pointerLocked) {
      const speed = settings?.mouseSpeed || 1
      sendInput({ type: 'mousemove', dx: e.movementX * speed, dy: e.movementY * speed })
    } else {
      // Compute the actual rendered video area within the element
      // (object-fit: contain means black bars may exist)
      const rect = videoEl.getBoundingClientRect()
      const vw = settings?.resolution?.[0] || frameWidth || videoEl.videoWidth || 1920
      const vh = settings?.resolution?.[1] || frameHeight || videoEl.videoHeight || 1080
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
    if (inputBlocked() || document.hidden || !streaming.value) return
    if (nativeMouse) {
      if (videoEl?.closest('[inert]')) return
      videoEl?.focus({ preventScroll: true })
      if (document.hasFocus()) resumeGamepad()
      if (!pointerLocked) onMousemove(e)
    }
    e.preventDefault()
    // Auto-capture pointer on first click for seamless mouse control
    if (
      (!nativeMouse || (!nativeMouse().nativePointer && nativeMouse().relative)) &&
      !pointerLocked &&
      videoEl &&
      !document.pointerLockElement
    ) {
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
    if (keyboardMouseBlocked() || !streaming.value) return
    e.preventDefault()
    const settings = nativeMouse?.()
    if (settings?.captured === false) return
    const direction = settings?.reverseScroll ? -1 : 1
    sendInput({ type: 'wheel', dx: e.deltaX * direction, dy: e.deltaY * direction })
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
  function applyResolution(resolution) {
    const target = streamContainerEl || videoEl
    if (!target) return
    const dpr = window.devicePixelRatio || 1
    const rect = target.getBoundingClientRect()
    if (rect.width < 1 || rect.height < 1) return
    const size = matchGameDisplay({
      width: Math.round(rect.width * dpr),
      height: Math.round(rect.height * dpr),
    }, resolution ? { resolution } : undefined)
    sendResize(size.width, size.height)
  }

  function bindInput(video, container) {
    videoEl = video
    streamContainerEl = container
    const keyboardTarget = nativeInput ? window : document
    keyboardTarget.addEventListener('keydown', onKeydown, true)
    keyboardTarget.addEventListener('keyup', onKeyup, true)
    document.addEventListener('pointerlockchange', onPointerlockchange)
    videoEl?.addEventListener('mousemove', onMousemove, true)
    videoEl?.addEventListener('mousedown', onMousedown, true)
    window.addEventListener('mouseup', onMouseup)
    videoEl?.addEventListener('contextmenu', onContextmenu)
    videoEl?.addEventListener('wheel', onWheel, { passive: false })
    resumeGamepad()
    if (android) removePadListener = listenAndroidPad(onAndroidPad)
    window.addEventListener('blur', suspendGamepad)
    window.addEventListener('focus', resumeGamepad)
    document.addEventListener('visibilitychange', visibilityChanged)
    if (nativeInput) return // Physical controllers stay with SDL.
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
    releaseInputs()
    const keyboardTarget = nativeInput ? window : document
    keyboardTarget.removeEventListener('keydown', onKeydown, true)
    keyboardTarget.removeEventListener('keyup', onKeyup, true)
    document.removeEventListener('pointerlockchange', onPointerlockchange)
    videoEl?.removeEventListener('mousemove', onMousemove, true)
    videoEl?.removeEventListener('mousedown', onMousedown, true)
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
  function keepGameActive(background = false) {
    if (!ws || ws.readyState !== WebSocket.OPEN) return false
    if (!background) leavingSocket = ws
    ws.send(JSON.stringify({ type: 'keep_active' }))
    return true
  }

  function closeTransport(keepFrame = false, overlap = false) {
    clearTimeout(candidateTimer)
    retireOutgoing()
    if (keepFrame && streaming.value) freezeVideo()
    clearTimeout(connectTimeout)
    releaseInputs()
    releaseGamepad()
    statsInterval.stop()
    resetVideo(keepFrame)
    const socket = ws
    parkingSocket = leavingSocket = undefined
    ws = null
    if (overlap) outgoing = { socket, peer: pc }
    else {
      if (socket && socket.readyState <= WebSocket.OPEN) socket.close()
      pc?.close()
    }
    pc = null
    dataChannel = null
    remoteDescriptionSet = false
    pendingCandidates = []
    if (videoEl) videoEl.srcObject = null
    streaming.value = false
    document.exitPointerLock?.()
  }

  async function stopStream(keepStatus = false) {
    switching = false
    resumeSession = null
    resumeWhenVisible = undefined
    clearTimeout(reconnectTimer)
    reconnectAttempts = 0
    closeTransport()
    if (!keepStatus) setStatus('idle', 'Ready')
  }

  // ── Stats ──
  let remotePath = false
  let videoBytes = 0
  let receivedBytes = 0,
    lastPayload = 0,
    minRtt = Infinity
  let outputFrames = 0
  let lastRendered = null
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
    target,
    targetFps,
    pressure = 0,
    stable = 0
  let scaleIndex = 0
  function tune() {
    if (!quality || (!nativeQuality && ws?.readyState !== WebSocket.OPEN)) return
    const fps = targetFps ?? quality.value.fps
    target ??= quality.value.bitrate
    const bitrate = Math.round(target * 1000)
    if (nativeQuality)
      return nativeQuality({
        bitrate,
        fps,
        ...(quality.value.dynamicResolution && { scale: scales[scaleIndex] }),
        ...(quality.value.framePacing && { framePacing: quality.value.framePacing }),
      })
    if (nativeVideo && fps !== displayFps && pc?.setDisplayRate) {
      displayFps = fps
      pc.setDisplayRate(fps).catch(() => {})
    }
    ws.send(
      JSON.stringify({
        type: 'quality',
        bitrate,
        fps,
        scale: quality.value.dynamicResolution ? scales[scaleIndex] : undefined,
      }),
    )
  }
  function applyQuality(starting = false, deviceChanged = false) {
    if (quality?.value.rumble === false || quality?.value.rumbleStrength === 0) stopRumble()
    target =
      starting === true
        ? startupRate()
        : (remotePath || android) && quality?.value.adaptive
          ? Math.min(target ?? startupRate(), quality.value.bitrate)
          : undefined
    // Clamp immediately, but require clean reports before raising the rate again.
    const cap = quality?.value.fps
    targetFps = deviceChanged && quality?.value.adaptive ? Math.min(targetFps ?? cap, cap) : cap
    if (!quality?.value.adaptive || starting === true) scaleIndex = 0
    healthy = bad = cooldown = pressure = stable = 0
    tune()
  }
  function bandwidth(kbps) {
    if (!quality?.value.adaptive || !Number.isFinite(kbps) || kbps < 1000 || kbps > 160000) return
    gccMbps = kbps / 1000
    gccAt = performance.now()
    if (gccMbps < target * 0.9 && streaming.value) {
      target = Math.max(1, Math.floor(gccMbps * 0.9))
      tune()
    }
  }
  function sampleNativeStats(info) {
    if (!quality || !Number.isFinite(info?.packets_received)) return
    target ??= quality.value.bitrate
    bandwidth(info.gcc_kbps)
    const loss = sampleVideo(
      {
        packetsReceived: info.packets_received,
        packetsLost: info.packets_lost,
        framesDecoded: info.frames,
        fps: info.fps,
        decode: info.decode_ms,
        rtt: info.rtt_ms,
        jitterMs: info.jitter_ms,
        availableMbps: estimate(),
        mbps: info.mbps,
      },
      performance.now(),
    )
    lastFrames = info.frames ?? null
    stats.value = {
      ...stats.value,
      loss,
      target,
      targetFps,
      encoderScale: scales[scaleIndex],
      reduced,
      stalled: performance.now() - lastFrameTime > 1500,
    }
  }
  let lastKeyframe = -Infinity
  function requestKeyframe(now) {
    if (now - lastKeyframe < 2000 || ws?.readyState !== WebSocket.OPEN) return
    lastKeyframe = now
    ws.send(JSON.stringify({ type: 'keyframe' }))
  }
  let reduced = false
  function sampleVideo(report, now) {
    reduced = false
    const progressing =
      report.framesDecoded == null || lastFrames == null || report.framesDecoded > lastFrames
    if (document.hidden || progressing) lastFrameTime = now
    const rtt = Number(report.rtt)
    if (rtt > 0) minRtt = Math.min(minRtt, rtt)
    const received = report.packetsReceived
    const lost = report.packetsLost || 0
    if (
      !Number.isFinite(received) ||
      lastPackets == null ||
      received < lastPackets ||
      lost < lastLost
    ) {
      if (received < lastPackets) {
        minRtt = rtt > 0 ? rtt : Infinity
        lastFrameTime = now
      }
      lastPackets = received
      lastLost = lost
      bad = healthy = cooldown = pressure = stable = 0
      return 0
    }
    const missing = Math.max(0, lost - lastLost)
    const total = received - lastPackets + missing
    lastPackets = received
    lastLost = lost
    const loss = total > 0 ? (100 * missing) / total : 0
    if (total < 30) {
      bad = healthy = pressure = stable = 0
      // A single late packet in a tiny sample is not a reliable loss rate.
      return 0
    }
    if (quality?.value.adaptive) {
      targetFps ??= quality.value.fps
      const previousFps = targetFps
      const previousScale = scaleIndex
      const nextState = adaptVideo(
        {
          report, quality: quality.value, rtt, minRtt, loss, progressing, remotePath, target,
          native: Boolean(android || nativeQuality), hidden: document.hidden,
        },
        { bad, healthy, pressure, stable, targetFps, scaleIndex },
      )
      const { reduce, strained } = nextState
      ;({ bad, healthy, pressure, stable, targetFps, scaleIndex } = nextState)
      const bandwidth = estimate()
      const ceiling = Math.min(
        quality.value.bitrate,
        bandwidth ? Math.max(1, Math.floor(bandwidth * 0.9)) : Infinity,
      )
      // Restore a proven LAN rate after two clean reports on a confirmed
      // direct path. Never bypass GCC, a user limit, or the energy budget.
      if (recoveringLan && (reduce || report.route === 'turn' || quality.value.saving))
        recoveringLan = false
      if (recoveringLan && healthy >= 2 && report.route === 'direct' && preferWifi()) {
        recoveringLan = false
        const safe = Math.min(ceiling, lastLan.bitrate)
        if (safe > target) {
          target = safe
          tune()
        }
      }
      if (
        !recoveringLan &&
        preferWifi() &&
        report.route === 'direct' &&
        healthy >= 2 &&
        !quality.value.saving &&
        !strained &&
        loss < 0.5
      ) {
        lastLan = { bitrate: Math.min(target, ceiling), at: now }
      }
      const severe = loss >= 10
      // Allow two reports for the encoder and in-flight packets to catch up.
      const reducing = cooldown === 0 && (severe || bad >= 2)
      if (cooldown > 0) cooldown--
      const recovering = target < ceiling * 0.75
      if (reducing || healthy >= (recovering ? 6 : 12)) {
        if (reducing) cooldown = 2
        const next = reducing
          ? Math.min(
              target,
              Math.max(Math.min(3, ceiling), Math.round(target * (severe ? 0.6 : 0.75))),
            )
          : Math.min(
              ceiling,
              target +
                Math.max(
                  1,
                  remotePath
                    ? Math.floor(target * 0.2)
                    : recovering
                      ? Math.ceil((ceiling - target) / 4)
                      : Math.round(ceiling * 0.05),
                ),
            )
        bad = healthy = 0
        if (next !== target) {
          reduced = next < target
          target = next
          if (previousFps === targetFps && previousScale === scaleIndex) tune()
        }
        if (reducing && !nativeQuality && (!progressing || severe)) requestKeyframe(now)
      }
      if (previousFps !== targetFps || previousScale !== scaleIndex) tune()
    }
    return loss
  }
  const statsInterval = useInterval(async () => {
    if (!pc) return
    try {
      const current = pc
      const s = await current.getStats()
      if (pc !== current) return
      const recentTiming = performance.now() - timingAt < 3000 ? timing : undefined
      const { rtt, route, availableMbps, payload } = gameTransport(s, recentTiming?.rtcpRtt ?? 0)
      receivedBytes += payload >= lastPayload ? payload - lastPayload : payload
      lastPayload = payload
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

          const bufferMs = counterDelay(
            report,
            lastReport,
            'jitterBufferDelay',
            'jitterBufferEmittedCount',
          )
          const processMs = counterDelay(
            report,
            lastReport,
            'totalProcessingDelay',
            'framesDecoded',
          )
          lastReport = report
          const frames = report.framesDecoded
          const measured =
            lastFrames != null && frames >= lastFrames && dt > 0
              ? Math.round((frames - lastFrames) / dt)
              : 0
          const rendered =
            Number.isFinite(s.rendered) &&
            lastRendered != null &&
            s.rendered >= lastRendered &&
            dt > 0
              ? s.rendered - lastRendered
              : null
          const decodedFps = report.framesPerSecond ?? measured
          const fps = rendered == null ? decodedFps : Math.round(rendered / dt)
          if (lastFrames != null && frames >= lastFrames && dt > 0) {
            outputFrames += rendered ?? frames - lastFrames
            measuredSeconds += dt
          }
          lastRendered = s.rendered
          const loss = sampleVideo(
            {
              packetsReceived: report.packetsReceived,
              packetsLost,
              framesDecoded: frames,
              fps: decodedFps,
              route,
              decode: decodeTime,
              jitterMs: jitter * 1000,
              rtt,
              availableMbps,
              mbps: bps / 1e6,
            },
            now,
          )
          lastFrames = frames ?? null
          stats.value = {
            mbps: (bps / 1e6).toFixed(1),
            fps,
            decodedFps,
            rendered: s.rendered,
            renderSkipped: s.renderSkipped,
            frameP95: s.frameP95,
            gapMs,
            chargeUah: s.chargeUah,
            frames: report.framesDecoded || 0,
            rtt,
            availableMbps,
            jitter: (jitter * 1000).toFixed(0),
            packetsLost,
            loss,
            target,
            targetFps,
            encoderScale: scales[scaleIndex],
            reduced,
            hardwareAccelerated: report.hardwareAccelerated,
            bufferMs,
            processMs,
            inputProbe: s.inputProbe,
            inputDispatchMs: s.inputDispatchMs,
            ...recentTiming,
            renderMs: s.renderMs,
            frequency: s.frequency,
            gccMbps: estimate(),
            averageFps: measuredSeconds ? Math.round(outputFrames / measuredSeconds) : null,
            videoBytes,
            receivedBytes,
            route,
            powerSave: s.powerSave,
            warm: s.warm,
            hot: s.hot,
            cellular: s.cellular,
            network: s.network,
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
      })
      if (document.hidden) lastFrameTime = performance.now()
      const stall = performance.now() - lastFrameTime
      stats.value.stalled = streaming.value && stall > 1500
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
    lastPayload = 0
    minRtt = Infinity
    lastBytes = 0
    lastReport = undefined
    lastDecodeTime = undefined
    lastFrames = lastRendered = null
    lastKeyframe = -Infinity
    lastPackets = lastLost = undefined
    lastFrameTime = lastTime = performance.now()
    applyQuality(true)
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
    resetControls,
    resumeGamepad,
    releaseInputs,
    setGameVolume,
    touchGamepad,
    sendGameInput,
    key,
    mouseButton,
    moveMouse,
    bindInput,
    unbindInput,
    armInputProbe: () => pc?.armInputProbe?.()?.catch(() => {}),
    applyResolution,
    applyQuality,
    renegotiate,
    handoff,
    sampleNativeStats,
    sendResize,
    toggleFullscreen,
    togglePointerLock,
    stopStream,
  }
}
