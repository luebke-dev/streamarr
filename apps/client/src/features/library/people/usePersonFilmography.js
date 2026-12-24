import { computed, ref, watch } from 'vue'
import { useAsyncResource } from 'src/shared/composables/useAsyncResource'
import { useWebSocket } from 'src/shared/api/useWebSocket'
import {
  getPerson,
  getPersonCredits,
  importPersonFilmography,
  invalidatePerson,
} from 'src/features/library/people/personApi'

function groupCredits(credits) {
  const unique = new Map()
  for (const { media_item: item, character, job } of credits) {
    if (!item?.guid || !['MOVIES', 'SHOWS'].includes(item.media_type)) continue
    if (!unique.has(item.guid)) unique.set(item.guid, { item, roles: new Set() })
    if (character || job) unique.get(item.guid).roles.add(character || job)
  }
  const groups = { movies: [], shows: [] }
  for (const { item, roles } of unique.values()) {
    groups[item.media_type.toLowerCase()].push({ ...item, credit: [...roles].join(', ') })
  }
  for (const group of Object.values(groups)) {
    group.sort((a, b) => (b.release_date || '').localeCompare(a.release_date || ''))
  }
  return groups
}

export function usePersonFilmography(guid) {
  const { subscribe, unsubscribe } = useWebSocket()
  const profile = useAsyncResource(() => getPerson(guid.value, { autoImport: !person.value }))
  const filmography = useAsyncResource(() => getPersonCredits(guid.value), { initial: [] })
  const person = profile.data
  const needsImport = computed(() =>
    Boolean(person.value?.tmdb_id && !person.value.metadata_imported),
  )
  const pending = ref(false)
  const importError = ref(false)
  let retry

  watch(
    guid,
    (id, _, cleanup) => {
      person.value = null
      filmography.data.value = []
      importError.value = pending.value = false
      if (!id) return

      let timer
      let generation = 0
      let active = true
      let polls = 0

      // Both results can arrive in either order. The shared resource also guards
      // against old responses arriving after a quick navigation from A to B to A.
      async function refresh({ fresh = true, followUp = false } = {}) {
        const current = ++generation
        clearTimeout(timer)
        if (fresh) await invalidatePerson(id)
        if (!active || current !== generation) return
        const wasImporting = needsImport.value
        await Promise.all([profile.refresh(), filmography.refresh()])
        if (!active || current !== generation) return
        pending.value = needsImport.value && polls < 20
        if (pending.value) {
          polls++
          timer = setTimeout(refresh, 6000)
        } else if (followUp || wasImporting) {
          // The import event precedes the workers that add individual titles.
          timer = setTimeout(async () => {
            await invalidatePerson(id)
            if (active && current === generation) await filmography.refresh()
          }, 3000)
        }
      }

      retry = async () => {
        if (pending.value && !filmography.error.value) return
        importError.value = false
        polls = 0
        if (needsImport.value && !filmography.error.value) {
          pending.value = true
          const current = ++generation
          clearTimeout(timer)
          try {
            await importPersonFilmography(id)
            if (active && current === generation) await refresh({ fresh: false, followUp: true })
          } catch {
            if (!active || current !== generation) return
            pending.value = false
            importError.value = true
          }
        } else {
          await refresh()
        }
      }

      function onUpdate(event) {
        if (event === 'person_credits_updated' && active) {
          importError.value = false
          return refresh({ followUp: true })
        }
      }
      subscribe('person', id, onUpdate)
      cleanup(() => {
        active = false
        clearTimeout(timer)
        unsubscribe('person', id, onUpdate)
      })
      void refresh({ fresh: false })
    },
    { immediate: true },
  )

  return {
    person,
    loading: profile.loading,
    creditsLoading: filmography.loading,
    creditsError: filmography.error,
    groups: computed(() => groupCredits(filmography.data.value || [])),
    needsImport,
    pending,
    importError,
    retry: () => retry?.(),
  }
}
