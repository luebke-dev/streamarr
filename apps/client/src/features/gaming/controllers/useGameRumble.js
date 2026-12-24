import { watch } from 'vue'
import { androidRumble } from 'src/platform/android/game'

// Keep the haptics target tied to player one. A phone pulse must not be
// delivered to a newly attached Xbox controller, or vice versa.
export function useGameRumble({
  android,
  controllerConnected,
  phoneRumble,
  quality,
  rumbleEnabled,
  streaming,
  browserPad,
  isSuspended,
}) {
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
      isSuspended() ||
      document.hidden ||
      (!phone && !controllerConnected.value)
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
    const pad = browserPad()
    if (!pad) {
      if (!android) return
      vibrating = { reset: () => androidRumble(0, 0) }
      return androidRumble(Math.ceil(strength(peak) * 255), time)
    }
    try {
      const actuator = pad.vibrationActuator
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

  return { rumble, stopRumble }
}
