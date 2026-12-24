import { onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { listenAndroidPad, setAndroidGameMode } from 'src/services/nativePlayerCapacitor'
import { localGamepads, neutral, padHeld } from 'src/features/gaming/controllers/gamepads'

// A grant represents one seat, even if several controllers are plugged into
// this client. Both input sources use the same connection and delta encoder.
export function useCompanionPad({ android, blocked, send }) {
  const connected = ref(false)
  let physical = neutral
  let touch = neutral
  let waitForRelease = false
  let stop
  let closed = false

  function publish() {
    if (closed || document.hidden || blocked.value) return
    if (touch === neutral) return send(physical)
    if (physical === neutral) return send(touch)

    // Hand each stick to touch as a pair so hardware drift cannot bend a swipe.
    const sticks = [...physical.sticks]
    for (const i of [0, 2]) {
      if (touch.sticks[i] || touch.sticks[i + 1]) {
        sticks[i] = touch.sticks[i]
        sticks[i + 1] = touch.sticks[i + 1]
      }
    }
    send({
      buttons: physical.buttons.map((down, i) => down || touch.buttons[i]),
      triggers: physical.triggers.map((value, i) => Math.max(value, touch.triggers[i])),
      sticks,
    })
  }
  function onTouch(state) {
    if (closed || blocked.value || document.hidden) return
    touch = state
    publish()
  }
  function onPad(_, state) {
    // Native pads emit edges directly and replay the same snapshot on every
    // display frame. The companion has no video stream that needs resync.
    if (state && physical === state) return
    connected.value = !!state
    physical = state || neutral
    if (blocked.value || waitForRelease) {
      waitForRelease = padHeld(physical)
      if (waitForRelease) physical = neutral
      if (blocked.value) return
    }
    publish()
  }

  watch(
    blocked,
    (paused) => {
      if (!paused) return
      waitForRelease = padHeld(physical)
      touch = physical = neutral
      send(neutral)
    },
    { flush: 'sync' },
  )

  onMounted(() => {
    // Listen first. Android immediately reports devices already attached.
    stop = localGamepads({ count: 1, listen: android ? listenAndroidPad : null, onPad })
    if (android) void setAndroidGameMode(true)
  })
  onBeforeUnmount(() => {
    closed = true
    stop?.()
    send(neutral)
    if (android) void setAndroidGameMode(false)
  })
  return { onTouch, connected }
}
