import { computed, ref } from 'vue'
import { readPreferences, writePreferences } from 'src/features/gaming/sessions/gamePreferences'

export function useGameTouchTools({
  touchDevice,
  embedded,
  controls,
  saved,
  guest,
  spectating,
  lensEnabled,
}) {
  const desktopTouch = ref(navigator.maxTouchPoints > 0)
  const keyboard = ref(false)
  const settingsOpen = ref(false)
  const hiddenTools = ref(Array.isArray(saved.hiddenTools) ? saved.hiddenTools : [])
  const shown = (key) => !touchDevice || !hiddenTools.value.includes(key)
  function toggleTool(key) {
    hiddenTools.value = shown(key)
      ? [...hiddenTools.value, key]
      : hiddenTools.value.filter((k) => k !== key)
    writePreferences({ ...readPreferences(), hiddenTools: hiddenTools.value })
  }
  const guestPad = ref(true)
  const touchMode = computed(() =>
    spectating.value
      ? 'off'
      : guest.value
        ? guestPad.value
          ? 'pad'
          : 'off'
        : controls.value.touchMode,
  )
  function chooseMode(mode) {
    if (guest.value) {
      if (mode === 'pad') guestPad.value = !guestPad.value
      return
    }
    if (embedded.value && !desktopTouch.value) {
      desktopTouch.value = true
      controls.value.touchMode = mode
      keyboard.value = false
      return
    }
    controls.value.touchMode = !keyboard.value && controls.value.touchMode === mode ? 'off' : mode
    keyboard.value = settingsOpen.value = false
  }
  const lensArmed = ref(false)

  const touchTools = computed(() => {
    if (spectating.value) return []
    const tools = []
    if (lensEnabled())
      tools.push({
        icon: 'mdi-magnify-plus-outline',
        label: 'touchLens',
        active: lensArmed.value,
        run: () => {
          lensArmed.value = !lensArmed.value
        },
      })
    if (!guest.value) {
      tools.push(
        {
          icon: 'mdi-mouse',
          label: 'gameTrackpad',
          active: controls.value.touchMode === 'mouse',
          run: () => chooseMode('mouse'),
        },
        {
          icon: 'mdi-keyboard',
          label: 'gameKeyboard',
          active: keyboard.value,
          run: () => {
            settingsOpen.value = false
            keyboard.value = !keyboard.value
          },
        },
      )
    }
    tools.push({
      icon: 'mdi-tune',
      label: 'gameOptions',
      active: settingsOpen.value,
      run: () => {
        settingsOpen.value = !settingsOpen.value
      },
    })
    return tools
  })

  return {
    touchDevice,
    desktopTouch,
    shown,
    toggleTool,
    touchMode,
    chooseMode,
    lensArmed,
    keyboard,
    settingsOpen,
    touchTools,
  }
}
