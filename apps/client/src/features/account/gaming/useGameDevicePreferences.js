import { computed, ref, shallowRef } from 'vue'
import {
  defaults,
  gameProfile,
  gameProfilePatch,
  readPreferences,
  writePreferences,
} from 'src/features/gaming/sessions/gamePreferences'

// The controls editor and an active game can write preferences while this
// view is open. Merge just the edited field into the latest stored values.
export function useGameDevicePreferences(initialNetwork = null) {
  const network = ref(initialNetwork)
  const selected = computed(() => (network.value === 'default' ? null : network.value))
  const saved = shallowRef(readPreferences())
  const error = ref(false)
  const settings = computed(() =>
    selected.value ? { ...saved.value, ...gameProfile(saved.value, selected.value) } : saved.value,
  )

  function save(next) {
    try {
      writePreferences(next)
      saved.value = next
      error.value = false
    } catch {
      error.value = true
    }
  }

  function update(key, value) {
    const latest = readPreferences()
    const profile = gameProfile(latest, selected.value)
    if (selected.value && Object.hasOwn(profile, key)) {
      const changes = gameProfilePatch(latest, selected.value, { ...profile, [key]: value })
      save({ ...latest, ...changes })
    } else save({ ...latest, [key]: value })
  }

  function reset(fields) {
    const latest = readPreferences()
    for (const key of fields) {
      if (Object.hasOwn(defaults, key)) latest[key] = defaults[key]
      else delete latest[key]
    }
    save(latest)
  }

  return { settings, network, update, reset, error }
}
