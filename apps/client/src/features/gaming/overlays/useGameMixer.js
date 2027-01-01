import { ref, computed, watch, onBeforeUnmount } from 'vue'
import { androidMediaVolume } from 'src/platform/android/media'
import { getNativePlayer } from 'src/platform/nativePlayer'
import { readPreferences, writePreferences } from 'src/features/gaming/sessions/gamePreferences'

export function useGameMixer(props, emit, { stored, episode, player, music, trackError }) {
  const muted = ref(false)
  const mixer = ref(false)
  const media = props.desktop || props.browser ? null : androidMediaVolume()
  const systemVolume = ref(null)
  let previousStep = 1
  let revision = 0
  function applyVolume(state) {
    if (!state?.max) return
    systemVolume.value = state
    if (state.step > 0) previousStep = state.step
  }
  async function setSystemVolume(step) {
    const version = ++revision
    try {
      const state = await (step == null ? media.read() : media.set(step))
      if (version === revision) applyVolume(state)
    } catch {
      // Older Android builds retain the local mixer.
    }
  }
  if (media) {
    const subscription = Promise.resolve(
      media.listen((state) => {
        revision++
        applyVolume(state)
      }),
    ).catch(() => null)
    setSystemVolume()
    watch(mixer, (open) => {
      if (open) setSystemVolume()
    })
    onBeforeUnmount(() => {
      revision++
      void subscription.then((listener) => listener?.remove()).catch(() => {})
    })
  }
  const channels = ['gameVolume', 'pipGameVolume', 'pipVideoVolume']
  const activeChannels = computed(() =>
    episode.value
      ? ['pipGameVolume', 'pipVideoVolume']
      : music.value
        ? ['pipGameVolume']
        : systemVolume.value
          ? []
          : ['gameVolume'],
  )
  const volumeIcon = computed(() => {
    const master = systemVolume.value
    const gain = activeChannels.value.length
      ? Math.max(...activeChannels.value.map((key) => levels.value[key]))
      : 100
    const loudest = master ? (gain * master.step) / master.max : gain
    return !loudest
      ? 'mdi-volume-off'
      : loudest <= 33
        ? 'mdi-volume-low'
        : loudest <= 66
          ? 'mdi-volume-medium'
          : 'mdi-volume-high'
  })
  const duck = ref(Boolean(stored.duckGame))
  watch(duck, () => writePreferences({ ...readPreferences(), duckGame: duck.value }))
  const levels = ref(
    Object.fromEntries(
      channels.map((key) => [
        key,
        Number.isFinite(stored[key]) ? Math.min(100, Math.max(0, stored[key])) : 100,
      ]),
    ),
  )
  const audible = {}
  async function setDesktopProperty(name, value) {
    const guid = episode.value
    try {
      await player.setTrackProperty(name, value)
    } catch {
      if (guid && guid === episode.value) trackError.value = true
    }
  }
  function toggleChannel(key) {
    adjust(key, levels.value[key] ? 0 : audible[key] || 100)
  }
  function adjust(key, level, persist = true) {
    if (levels.value[key]) audible[key] = levels.value[key]
    levels.value[key] = level
    if (key !== 'pipVideoVolume')
      emit('game-volume', (level / 100) * (key === 'pipGameVolume' && ducking.value ? 0.35 : 1))
    else if (props.desktop) {
      void setDesktopProperty('volume', level)
    } else if (props.browser) player.setVolume(level / 100)
    else
      getNativePlayer()
        ?.playbackExtras({ itemGuid: episode.value, videoVolume: level / 100 })
        .catch(() => {})
    if (persist) persistVolume(key)
  }
  function persistVolume(key) {
    writePreferences({ ...readPreferences(), [key]: levels.value[key] })
  }
  function restoreGameVolume() {
    emit('game-volume', media ? 1 : levels.value.gameVolume / 100)
  }
  restoreGameVolume()
  watch(
    () => props.editing,
    () => {
      mixer.value = false
    },
  )
  watch([duck, episode], ([enabled, itemGuid]) => {
    if (props.desktop && itemGuid && !music.value) {
      void setDesktopProperty('duckGame', enabled)
    } else if (!props.desktop && !props.browser && itemGuid)
      getNativePlayer()
        ?.playbackExtras?.({ itemGuid, duckGame: enabled })
        .catch(() => {})
  })
  const ducking = computed(
    () =>
      !!(
        duck.value &&
        episode.value &&
        !music.value &&
        player.state.value.dialogue &&
        !player.state.value.paused &&
        !player.state.value.ended &&
        player.state.value.active !== false
      ),
  )
  watch(ducking, (lowered) => {
    if (episode.value && !music.value)
      emit('game-volume', (levels.value.pipGameVolume / 100) * (lowered ? 0.35 : 1))
  })

  function toggleSystemVolume() {
    return setSystemVolume(systemVolume.value?.step ? 0 : previousStep)
  }

  // A transfer can bring a temporary music level without changing device preferences.
  let previousMusicVolume = null
  function applyMusicVolume(level) {
    if (!Number.isInteger(level) || level < 0 || level > 100) return
    previousMusicVolume = music.value.volume
    music.value.setVolume(level / 100, false)
  }
  function restoreMusicVolume() {
    if (previousMusicVolume !== null) music.value.setVolume(previousMusicVolume, false)
    previousMusicVolume = null
  }
  function adjustMusic(level) {
    previousMusicVolume = null
    music.value.setVolume(level)
  }

  function restoreMix(media) {
    // Restore the session mix without changing Android's system volume or local defaults.
    for (const [channel, value] of [
      ['pipGameVolume', media.game_volume],
      ['pipVideoVolume', media.video_volume],
    ]) {
      if (Number.isInteger(value) && value >= 0 && value <= 100) levels.value[channel] = value
    }
  }

  return {
    duck,
    muted,
    mixer,
    levels,
    activeChannels,
    adjust,
    toggleChannel,
    persistVolume,
    volumeIcon,
    systemVolume,
    setSystemVolume,
    toggleSystemVolume,
    restoreGameVolume,
    adjustMusic,
    applyMusicVolume,
    restoreMusicVolume,
    restoreMix,
  }
}
