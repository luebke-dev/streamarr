import { onScopeDispose, shallowReactive, watch } from 'vue'
import { logger } from 'src/shared/utils/logger'
import { getFilters } from './searchApi'
import { isEmptyFilterValue } from './searchOptions'

// Only these chips require a lookup to turn their IDs into labels.
const ids = [
  'genre_id',
  'genre_ids',
  'exclude_genre_ids',
  'platform_id',
  'platform_ids',
  'exclude_platform_ids',
  'person_guid',
  'exclude_person_guid',
]
const named = (row) => ({ label: row.name, value: row.id })
const literal = (value) => ({ label: String(value), value })

export function useSearchFilterOptions(expanded, filters) {
  const options = shallowReactive({})
  const controller = new AbortController()
  let all
  let pending = false

  async function load() {
    if (pending || all) return
    pending = true
    try {
      const data = await getFilters(controller.signal)
      if (controller.signal.aborted) return
      all = {
        genreOptions: (data.genres || []).map(named),
        platformOptions: (data.platforms || []).map(named),
        personOptions: (data.persons || []).map(named),
        yearOptions: (data.years || []).map((year) => literal(Number(year))),
        studioOptions: (data.studios || []).map(literal),
        containerOptions: (data.containers || []).map(literal),
        contentRatingOptions: (data.content_ratings || []).map(literal),
      }
      Object.assign(options, all)
    } catch (error) {
      if (!controller.signal.aborted) logger.warn('[Search] Filter option load failed:', error)
    } finally {
      pending = false
    }
  }

  watch(
    [expanded, () => ids.some((id) => !isEmptyFilterValue(filters.value[id]))],
    ([open, needsNames]) => {
      if (!open && all) Object.assign(options, all)
      if (open || needsNames) void load()
    },
    { immediate: true },
  )
  onScopeDispose(() => controller.abort())

  function filter(key) {
    return (input, update) => {
      const needle = input.toLowerCase()
      update(() => {
        if (!all) return
        options[key] = needle
          ? all[key].filter(({ label }) => label.toLowerCase().includes(needle))
          : all[key]
      })
    }
  }
  return {
    options,
    filterGenreOptions: filter('genreOptions'),
    filterPersonOptions: filter('personOptions'),
    filterStudioOptions: filter('studioOptions'),
  }
}
