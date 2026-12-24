import { computed, ref } from 'vue'
import { assignSeat } from 'src/features/gaming/couch-play/couchLayout'
import { localGamepads } from 'src/features/gaming/controllers/gamepads'
import { listenAndroidPad, setAndroidGameMode } from 'src/platform/android/game'
import { isAndroidApp } from 'src/platform/runtime'
import { useCouchMode } from 'src/shared/navigation/useCouchMode'

// Physical inputs stay bound to the same seat across hot-plug events.
// Changing seats releases held controls first and consumes the selection key.
export function useCouchControls(screens, tilesFor, native, onGuide, monitors) {
  const count = screens.length
  const couch = useCouchMode()
  const android = isAndroidApp()
  const routing = ref(screens.map((s) => s.index))
  const connected = ref(screens.map(() => false))
  const assigning = ref(null)
  const blocked = ref(false)
  const outputs = ref([])
  const moving = ref(false)
  const rects = computed(() => tilesFor(monitors.value, outputs.value))
  let outputTimer,
    revision = 0
  async function refreshOutputs() {
    try {
      const current = await native({ action: 'outputs' })
      if (!closed) outputs.value = current
    } catch {
      outputs.value = []
    } finally {
      if (!closed) outputTimer = setTimeout(refreshOutputs, 3000)
    }
  }
  async function move(targets) {
    if (
      closed ||
      moving.value ||
      !native ||
      targets.length !== count ||
      targets[0] !== null ||
      targets.every((id, i) => id === monitors.value[i])
    )
      return
    moving.value = true
    ++revision
    try {
      const current = await native({
        action: 'monitors',
        monitors: targets,
        rects: tilesFor(targets, outputs.value),
      })
      if (!closed) monitors.value = current
    } finally {
      moving.value = false
      ++revision
    }
  }
  const down = new Set()
  let waitForRelease = false,
    remove,
    update,
    closed = false,
    opened = false
  function select(index) {
    assigning.value = assigning.value === index ? null : index
    waitForRelease = down.size > 0
    for (const screen of screens) screen.pad(null)
  }
  function swap(input) {
    routing.value = assignSeat(routing.value, input, assigning.value)
    assigning.value = null
    waitForRelease = true
  }
  function onPad(input, state) {
    connected.value[input] = !!state
    const pressed = state?.buttons.some(Boolean)
    const fresh = pressed && !down.has(input)
    if (pressed) down.add(input)
    else down.delete(input)
    if (blocked.value || assigning.value !== null || waitForRelease) {
      screens[routing.value[input]].pad(null)
      if (!blocked.value && assigning.value !== null && !waitForRelease && fresh) swap(input)
      else if (!down.size) waitForRelease = false
      return
    }
    screens[routing.value[input]].pad(state)
  }

  async function syncNative() {
    if (closed) return
    const target = assigning.value
    const version = revision
    try {
      const result = await native({
        action: 'update',
        routing: routing.value,
        monitors: monitors.value,
        rects: rects.value,
        volume: screens.map((s) => s.volume / 100),
        viewport: [window.innerWidth, window.innerHeight].map((n) =>
          Math.round(n * window.devicePixelRatio),
        ),
        focused: document.hasFocus() && !blocked.value,
        assign: target,
      })
      if (closed) return
      if (target !== null && assigning.value === target && result.pressed != null)
        swap(result.pressed)
      connected.value = result.connected
      if (
        !moving.value &&
        version === revision &&
        result.monitors?.some((id, i) => id !== monitors.value[i])
      ) {
        monitors.value = result.monitors
        // Reflow all returned seats on the main screen in the next frame.
        update = setTimeout(syncNative, 0)
        return
      }
      screens.forEach((s, i) => {
        if (['playing', 'connecting'].includes(s.phase) && result.phases[i])
          s.phase = result.phases[i]
      })
      if (result.menu) onGuide()
    } catch {
      for (const s of screens) if (['playing', 'connecting'].includes(s.phase)) s.phase = 'failed'
    }
    if (!closed) update = setTimeout(syncNative, 200)
  }
  async function start() {
    couch.setSuppressed(true)
    if (native) {
      await native({ action: 'open', count })
      if (closed) return native({ action: 'close' })
      opened = true
      document.body.classList.add('streamarr-native-video')
      void refreshOutputs()
      void syncNative()
    } else {
      if (typeof RTCPeerConnection === 'undefined') throw new Error('WebRTC unavailable')
      remove = localGamepads({
        count,
        replayNative: true,
        onPad,
        onGuide,
        listen: android ? listenAndroidPad : null,
      })
      if (android) {
        await setAndroidGameMode(true, count)
        if (closed) await setAndroidGameMode(false)
      }
    }
  }

  async function stop() {
    closed = true
    clearTimeout(update)
    clearTimeout(outputTimer)
    remove?.()
    couch.setSuppressed(false)
    if (opened) {
      document.body.classList.remove('streamarr-native-video')
      await native({ action: 'close' })
    } else if (android) await setAndroidGameMode(false)
  }
  return {
    rects,
    connected,
    assigning,
    routing,
    select,
    start,
    stop,
    blocked,
    outputs,
    moving,
    move,
  }
}
