import { broadcastConstraints, playFacecam } from 'src/utils/broadcastInputs'
import { onBeforeUnmount, reactive, shallowRef, watch } from 'vue'
import { twitchCommand } from 'src/services/lightraysService'

export function useBroadcastDevices(session, enabled, notify, removeBackground) {
  const states = reactive({ mic: 'off', facecam: 'off' })
  // Use the local crop for preview. Segmentation runs only on the studio output.
  const preview = shallowRef(null)
  const devices = new Map()
  function stop(kind) {
    const d = devices.get(kind)
    if (!d) return
    devices.delete(kind)
    if (kind === 'facecam') preview.value = null
    states[kind] = 'off'
    clearInterval(d.renew)
    clearInterval(d.frames)
    clearTimeout(d.timer)
    d.stream?.getTracks().forEach((track) => track.stop())
    if (d.video) d.video.srcObject = null
    d.socket?.close()
    void d.context?.close()
  }
  function stopAll() {
    stop('facecam')
    stop('mic')
  }
  function hidden() {
    if (document.hidden) stopAll()
  }
  watch([session, enabled], stopAll, { flush: 'sync' })
  document.addEventListener('visibilitychange', hidden)
  window.addEventListener('pagehide', stopAll)
  window.addEventListener('streamarr-stop-capture', stopAll)
  onBeforeUnmount(() => {
    stopAll()
    document.removeEventListener('visibilitychange', hidden)
    window.removeEventListener('pagehide', stopAll)
    window.removeEventListener('streamarr-stop-capture', stopAll)
  })
  async function toggleDevice(kind) {
    if (devices.has(kind)) return stop(kind)
    if (!enabled() || document.hidden) return
    const d = {},
      mic = kind === 'mic',
      cutout = !mic && removeBackground(),
      id = session()
    devices.set(kind, d)
    states[kind] = 'pending'
    const current = () => devices.get(kind) === d
    let stage = 'deviceError'
    function fail(reason = stage) {
      if (current()) {
        stop(kind)
        notify(kind, reason)
      }
    }
    try {
      if (mic) {
        d.context = new AudioContext({ sampleRate: 48000 })
        await d.context.resume()
        if (!current()) return
        await d.context.audioWorklet.addModule('/broadcast-mic.js')
        if (!current()) return
      }
      const stream = await navigator.mediaDevices.getUserMedia(broadcastConstraints(kind))
      if (!current()) {
        stream.getTracks().forEach((t) => t.stop())
        return
      }
      d.stream = stream
      for (const track of stream.getTracks()) track.onended = () => fail('deviceEnded')
      if (!mic) {
        stage = 'cameraPreviewError'
        d.timer = setTimeout(() => fail(), 8000)
        d.video = document.createElement('video')
        await playFacecam(d.video, stream)
        if (!current()) return
        clearTimeout(d.timer)
      }
      stage = 'deviceTicketError'
      const { url, ticket } = await twitchCommand(id, kind)
      if (!current()) return
      if (!url?.startsWith('wss://') || !ticket) throw Error()
      stage = 'deviceSocketError'
      const socket = (d.socket = new WebSocket(url))
      d.timer = setTimeout(() => fail(), 8000)
      socket.onopen = () => {
        if (current()) socket.send(cutout ? 'cutout:' + ticket : ticket)
      }
      socket.onerror = socket.onclose = () => fail()
      const send = (bytes) => {
        if (current() && socket.readyState === 1 && socket.bufferedAmount < 65536)
          socket.send(bytes)
      }
      socket.onmessage = async (e) => {
        if (!current()) return
        if (e.data !== (cutout ? 'ready:cutout' : 'ready') || states[kind] !== 'pending')
          return fail()
        try {
          if (mic) {
            const node = new AudioWorkletNode(d.context, 'studio-input', { numberOfOutputs: 0 })
            node.port.onmessage = (event) => send(event.data)
            node.onprocessorerror = () => fail('deviceError')
            d.source = d.context.createMediaStreamSource(stream)
            d.source.connect(node)
          } else {
            const video = d.video
            const canvas = document.createElement('canvas')
            canvas.width = 320
            canvas.height = 180
            const ctx = canvas.getContext('2d', { alpha: false })
            let drawing = false
            d.frames = setInterval(() => {
              if (
                drawing ||
                !video.videoWidth ||
                video.readyState < 2 ||
                socket.bufferedAmount >= 65536
              )
                return
              const w = video.videoWidth,
                h = video.videoHeight,
                scale = Math.max(320 / w, 180 / h)
              ctx.drawImage(
                video,
                (320 - w * scale) / 2,
                (180 - h * scale) / 2,
                w * scale,
                h * scale,
              )
              if (!preview.value) preview.value = canvas
              drawing = true
              canvas.toBlob(
                (blob) => {
                  drawing = false
                  if (blob) send(blob)
                },
                'image/jpeg',
                0.72,
              )
            }, 80)
          }
          clearTimeout(d.timer)
          states[kind] = 'live'
          d.renew = setInterval(async () => {
            try {
              const next = await twitchCommand(id, kind)
              if (current()) socket.send(next.ticket)
            } catch {
              fail()
            }
          }, 20000)
        } catch {
          fail()
        }
      }
    } catch (error) {
      if (stage === 'deviceError') {
        if (error?.name === 'NotAllowedError') return fail('deviceDenied')
        if (['NotFoundError', 'OverconstrainedError'].includes(error?.name))
          return fail('deviceMissing')
        if (['NotReadableError', 'AbortError'].includes(error?.name)) return fail('deviceBusy')
      }
      fail()
    }
  }
  return { states, preview, stopAll, toggleDevice }
}
