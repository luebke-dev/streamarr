import { ref, computed, watch } from 'vue'
import {
  videoRate,
  webVideoRate,
  gameLimits,
  gameBatteryBudget,
  gameProfile,
  gameProfilePatch,
  gameSourceFps,
  readPreferences,
  writePreferences,
} from 'src/utils/gamePreferences'

export function useGameQuality({ saved, android, desktop, props, player }) {
  let qualityTimer
  const linkInfo = ref({})
  const network = ref(
    desktop
      ? props.desktopState.network
      : navigator.connection?.type === 'cellular'
        ? 'cellular'
        : 'wifi',
  )
  const initial = android || desktop ? gameProfile(saved, network.value) : saved
  const sourceFps = gameSourceFps(saved)
  const autoRate = ref(!initial.bitrate)
  const sourceSize = ref(props.desktopState || props.gameSize || { width: 1280, height: 720 })
  const suggestedRate = (fps) =>
    (desktop ? videoRate : webVideoRate)({ ...saved, bitrate: 0, fps }, sourceSize.value) / 1000
  const quality = ref({
    framePacing: saved.framePacing || 'balanced',
    fps: initial.fps,
    bitrate: initial.bitrate || suggestedRate(initial.fps),
    adaptive: initial.adaptive !== false,
    rumble: saved.rumble !== false,
    rumbleStrength: saved.rumbleStrength ?? 100,
    energySaver: !!saved.energySaver,
    ...((android || desktop) && { playMinutes: saved.playMinutes || 0 }),
  })
  const device = ref({})
  const estimateBattery = gameBatteryBudget()
  const batteryTime = computed(() => {
    const { minutes, charging } = device.value
    if (charging || minutes == null) return ''
    return minutes < 60
      ? minutes + ' min'
      : Math.floor(minutes / 60) + 'h ' + String(minutes % 60).padStart(2, '0') + 'm'
  })
  // Manual override belongs to this stream, independent of the saved automatic policy.
  const forceSaving = ref(false)
  function toggleSaving() {
    forceSaving.value = !forceSaving.value
    player().applyQuality()
  }
  const effective = computed(() =>
    gameLimits(
      {
        ...quality.value,
        forceSaving: forceSaving.value,
        fps: android ? Math.min(sourceFps, quality.value.fps) : quality.value.fps,
        sourceFps,
        dynamicResolution: android || desktop,
        link: android ? { ...linkInfo.value, network: network.value } : undefined,
      },
      device.value,
    ),
  )
  function tuneQuality() {
    if (autoRate.value) quality.value.bitrate = suggestedRate(quality.value.fps)
    clearTimeout(qualityTimer)
    qualityTimer = null
    const prefs = readPreferences()
    const { fps, bitrate, adaptive, ...shared } = quality.value
    const profile = { fps, bitrate: autoRate.value ? 0 : bitrate, adaptive }
    writePreferences({
      ...prefs,
      ...gameProfilePatch(prefs, android || desktop ? network.value : null, profile),
      ...shared,
    })
    player().applyQuality()
  }
  function changeAdaptation() {
    tuneQuality()
    // The GStreamer pacer is part of the negotiated transport.
    if (android) player().renegotiate()
  }
  function changePacing(mode) {
    if (quality.value.framePacing === mode) return
    quality.value.framePacing = mode
    tuneQuality()
    if (android) player().renegotiate()
  }
  function syncNetwork() {
    const type = device.value.network
    const next = ['wifi', 'cellular'].includes(type) ? type : navigator.connection?.type
    if (!['wifi', 'cellular'].includes(next)) return
    switchProfile(next)
  }
  if (desktop) watch(() => props.desktopState.network, switchProfile)
  function switchProfile(next) {
    if (network.value === next) return
    if (qualityTimer) tuneQuality()
    network.value = next
    const profile = gameProfile(readPreferences(), next)
    autoRate.value = !profile.bitrate
    Object.assign(quality.value, profile, {
      bitrate: profile.bitrate || suggestedRate(profile.fps),
    })
    player().applyQuality()
  }
  function setManualRate() {
    autoRate.value = false
    queueQuality()
  }
  function queueQuality() {
    clearTimeout(qualityTimer)
    qualityTimer = setTimeout(tuneQuality, 250)
  }

  function flushQuality() {
    if (qualityTimer) tuneQuality()
  }
  function trackStreamQuality(stats, interrupted) {
    // A joined stream may be smaller than the display. Re-evaluate only on
    // resolution changes so a stats tick cannot undo congestion control.
    watch(
      () => stats.value?.resolution,
      (size) => {
        const match = /^(\d+)[x×](\d+)$/.exec(size || '')
        if (
          stats.value?.encoderScale < 100 ||
          !match ||
          !autoRate.value ||
          !+match[1] ||
          !+match[2]
        )
          return
        sourceSize.value = { width: +match[1], height: +match[2] }
        const rate = suggestedRate(quality.value.fps)
        if (rate !== quality.value.bitrate) {
          quality.value.bitrate = rate
          player().applyQuality()
        }
      },
    )
    if (android || desktop)
      watch(stats, (value) => {
        if (!value || interrupted.value) return
        const previous = effective.value
        const pluggedIn = android && value.charging === true && !device.value.charging
        if (pluggedIn) forceSaving.value = false
        const budget = estimateBattery(
          value,
          quality.value.energySaver ? quality.value.playMinutes : 0,
        )
        device.value = { ...value, ...budget }
        if (value.network)
          linkInfo.value = { frequency: value.frequency, ethernet: value.network === 'ethernet' }
        if (android) syncNetwork()
        if (previous.fps !== effective.value.fps || previous.bitrate !== effective.value.bitrate)
          player().applyQuality(false, !pluggedIn)
      })
  }
  return {
    linkInfo,
    network,
    sourceFps,
    sourceSize,
    quality,
    device,
    batteryTime,
    forceSaving,
    toggleSaving,
    effective,
    changeAdaptation,
    changePacing,
    setManualRate,
    queueQuality,
    syncNetwork,
    trackStreamQuality,
    flushQuality,
  }
}
