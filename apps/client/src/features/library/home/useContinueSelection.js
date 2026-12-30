import { computed, inject, onBeforeUnmount, provide, shallowReactive, watch } from 'vue'
import { isMediaGuid } from 'src/shared/utils/posterUrls'

const reportContinue = Symbol('continue-cards')

// New device sessions can appear while a cached page is already on screen.
// Only changes to the card IDs matter, never position or heartbeat updates.
export function reportContinueCards(rows) {
  const sources = inject(reportContinue, null)
  if (!sources) return
  const key = Symbol()
  watch(
    () => {
      const ids = new Set()
      for (const row of rows.value) {
        const media = row.media_item?.guid || row.episode_guid || row.movie_guid || row.song_guid
        const context = row.show_guid || row.music_context?.guid
        if (isMediaGuid(media)) ids.add(media)
        if (isMediaGuid(context)) ids.add(context)
      }
      return [...ids].sort().join(',')
    },
    (ids) => sources.set(key, ids ? ids.split(',') : []),
    { immediate: true },
  )
  onBeforeUnmount(() => sources.delete(key))
}

export function useContinueSelection(sections, refill) {
  const sources = shallowReactive(new Map())
  provide(reportContinue, sources)
  const selection = computed(() => {
    const ids = new Set([...sources.values()].flat())
    if (!ids.size) return { rows: sections.value, request: '' }
    let overlap = false
    function keep(card) {
      const item = card.media_item || card
      return !ids.has(item.guid || item.id)
    }
    const rows = sections.value.map((row) => {
      // Continue is a shortcut. It can share a title with the hero without
      // evicting a slide or triggering a refill on every playback update.
      if (row.section_type === 'hero_carousel') return row
      let result = row
      const items = row.rendered_items
      if (items?.some((item) => !keep(item))) {
        result = { ...row, rendered_items: items.filter(keep) }
      }
      for (const field of ['rendered_genres', 'rendered_prefix_lists']) {
        const groups = row[field]
        if (!groups?.some((group) => group.items.some((item) => !keep(item)))) continue
        result = {
          ...result,
          [field]: groups.map((group) => ({
            ...group,
            items: group.items.filter(keep),
          })),
        }
      }
      if (row !== result) overlap = true
      return result
    })
    return { rows, request: overlap ? [...ids].sort().slice(0, 40).join(',') : '' }
  })
  // Hide only the temporary overlap until the server can refill every row
  // with the next authorized candidates. Never poll for a new selection.
  watch(
    () => selection.value.request,
    (key) => {
      if (key) refill(key.split(','))
    },
  )
  return computed(() => selection.value.rows)
}
