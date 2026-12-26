import { shallowRef } from 'vue'
import { useStreamReadiness } from 'src/features/playback/useStreamReadiness'
import { useStreamSwap } from 'src/features/playback/useStreamSwap'

// Use the same Video.js transport, readiness check and per-player VHS token
// as PlayPage. The game keeps its own WebRTC element and input handlers.
export function useBrowserGameVideo(host, { onSeek, onProgress }) {
  const state = shallowRef({})
  const videoJsPlayer = shallowRef(null)
  const playToken = shallowRef('')
  const { setupXhrAuth } = useStreamSwap({ videoJsPlayer, playToken })
  const { waitForHlsStreamReady, clearStreamReadinessTimers } = useStreamReadiness()
  let generation = 0
  let offset = 0
  function stop() {
    generation++
    clearStreamReadinessTimers()
    const old = videoJsPlayer.value
    videoJsPlayer.value = null
    old?.dispose()
    playToken.value = ''
    state.value = {}
  }
  async function open(request) {
    stop()
    const id = generation
    const { default: videojs } = await import('video.js')
    if (id !== generation) return
    playToken.value = request.token
    if (request.isTranscode) {
      const ready = await waitForHlsStreamReady(request.sessionId, request.token)
      if (id !== generation) return
      if (!ready) throw new Error('Video playlist unavailable')
    }
    const video = document.createElement('video')
    video.playsInline = true
    video.className = 'video-js'
    host.value.appendChild(video)
    const v = videojs(video, {
      controls: false,
      fill: true,
      preload: 'auto',
      inactivityTimeout: 0,
      html5: { vhs: { overrideNative: true }, nativeAudioTracks: false, nativeVideoTracks: false },
    })
    videoJsPlayer.value = v
    offset = Number(request.streamOffset) || 0
    let lastReport = performance.now()
    const update = (patch = {}) => {
      if (id !== generation) return
      const position = offset + (v.currentTime() || 0)
      const duration =
        Number(request.mediaDuration) || (Number.isFinite(v.duration()) ? offset + v.duration() : 0)
      const wasPaused = state.value.paused
      state.value = { ...state.value, position, duration, paused: v.paused(), ...patch }
      const changed = wasPaused !== state.value.paused
      if (changed || (!state.value.paused && performance.now() - lastReport >= 10000)) {
        lastReport = performance.now()
        onProgress(position, duration)
      }
    }
    v.on('xhr-hooks-ready', () => setupXhrAuth('Game'))
    v.on(['timeupdate', 'pause', 'play', 'durationchange'], () => update())
    v.on('ended', () => update({ ended: true }))
    v.on('error', () => update({ error: true, errorCode: v.error?.()?.code }))
    v.one('loadedmetadata', () => {
      if (id !== generation) return
      const start = (request.startPosition || 0) - offset
      if (start > 0) v.currentTime(start)
      update({ loaded: true })
      if (!request.startPaused) setPaused(false)
    })
    v.volume(request.videoVolume)
    v.src({ src: request.url, type: request.mimeType })
    setupXhrAuth('Game')
  }
  function setPaused(paused) {
    const v = videoJsPlayer.value
    if (paused) v?.pause()
    else
      v?.play()?.catch(() => {
        if (v === videoJsPlayer.value) state.value = { ...state.value, paused: true }
      })
  }
  function seek(seconds, relative = false) {
    const v = videoJsPlayer.value
    if (!v) return
    const position = Math.max(0, seconds + (relative ? state.value.position : 0))
    const local = position - offset
    const ranges = v.seekable()
    for (let i = 0; i < ranges.length; i++) {
      if (local >= ranges.start(i) && local <= ranges.end(i)) return v.currentTime(local)
    }
    return onSeek(position, v.paused())
  }
  return {
    state,
    open,
    stop,
    seek,
    setPaused,
    setVolume: (gain) => videoJsPlayer.value?.volume(gain),
  }
}
