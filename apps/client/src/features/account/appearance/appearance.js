import { defineStore } from 'pinia'
import { computed, ref, shallowRef, watchEffect } from 'vue'
import { libraryColors } from 'src/shared/utils/libraryColors'
import { displayPreferences } from 'src/shared/api/displayPreferences'
import {
  accountColors,
  applyAccountColors,
  applyBranding,
  colorRoles,
  isOpaqueHex,
  themeColors,
} from 'src/shared/utils/brandingTheme'

const preferences = displayPreferences('appearance')

export const useAppearanceStore = defineStore('appearance', () => {
  const defaults = shallowRef({ ...themeColors(), ...libraryColors })
  const saved = ref({})
  const draft = ref(null)
  const status = ref('idle')
  const saving = ref(false)
  const current = computed(() => draft.value ?? saved.value)
  const values = computed(() => ({ ...defaults.value, ...current.value }))
  const valid = computed(() => colorRoles.every((role) => isOpaqueHex(values.value[role])))
  const dirty = computed(() => colorRoles.some((role) => current.value[role] !== saved.value[role]))
  let version = 0

  let restoreTheme
  watchEffect(
    (cleanup) => {
      restoreTheme = applyAccountColors(current.value)
      cleanup(() => restoreTheme())
    },
    { flush: 'sync' },
  )

  // A slow theme can arrive after login or even during a palette preview.
  // Read its true defaults, then layer the current account back on top.
  function setServerTheme(configuration, theme) {
    restoreTheme()
    try {
      applyBranding(configuration, theme)
      defaults.value = { ...themeColors(), ...libraryColors }
    } finally {
      restoreTheme = applyAccountColors(current.value)
    }
  }

  async function load() {
    if (status.value === 'idle' || saving.value || draft.value || document.hidden) return
    const request = ++version
    const background = status.value === 'ready'
    if (!background) status.value = 'loading'
    try {
      const { colors } = await preferences.read()
      if (request !== version || draft.value) return
      saved.value = accountColors(colors)
      status.value = 'ready'
    } catch {
      if (request === version && !background) status.value = 'error'
    }
  }

  // The same app window can sign in to a different account or server.
  function connect() {
    status.value = 'loading'
    void load()
    document.addEventListener('visibilitychange', load)
    window.addEventListener('online', load)
    return () => {
      document.removeEventListener('visibilitychange', load)
      window.removeEventListener('online', load)
      version++
      status.value = 'idle'
      saved.value = {}
      draft.value = null
      saving.value = false
    }
  }

  function edit(changes) {
    if (saving.value || status.value !== 'ready') return
    draft.value = changes
    if (!dirty.value) draft.value = null
  }

  function discard() {
    draft.value = null
  }

  async function save() {
    if (saving.value || !dirty.value || !valid.value) return
    const request = ++version
    const colors = accountColors(current.value)
    saving.value = true
    try {
      await preferences.save({ colors })
      if (request !== version) return
      saved.value = colors
      discard()
      return true
    } catch {
      if (request === version) return false
    } finally {
      if (request === version) saving.value = false
    }
  }

  return {
    defaults,
    status,
    saving,
    current,
    values,
    valid,
    dirty,
    setServerTheme,
    connect,
    load,
    edit,
    discard,
    save,
  }
})
