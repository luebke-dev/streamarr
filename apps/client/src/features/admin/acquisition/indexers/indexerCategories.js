// Values are persisted in the indexer configuration. Keep filters and labels in sync with the editor.
export const indexerMediaTypes = {
  movie: 'createIndexer.movies',
  show: 'createIndexer.series',
  music: 'createIndexer.music',
  game: 'createIndexer.games',
  book: 'createIndexer.books',
  audiobook: 'createIndexer.audiobooks',
  other: 'createIndexer.other',
}

const autoDetectType = (id) => {
  if (id >= 2000 && id < 3000) return 'movie'
  if (id >= 5000 && id < 6000) return 'show'
  if (id >= 3000 && id < 3500) return 'music'
  if (id >= 6000 && id < 7000) return 'game'
  if (id >= 7000 && id < 8000) return 'book'
  return 'other'
}

// The capability tree describes the available choices. It is not authoritative
// for previously saved mappings (e.g. custom categories without an ID).
export function indexerCategoryGroups(available, selected) {
  const saved = new Map(selected.map((category) => [category.newznab_category_id, category]))
  const used = new Set()
  const groups = []
  for (const parent of available) {
    const choices = parent.subcategories?.length ? parent.subcategories : [parent]
    const items = []
    for (const choice of choices) {
      const { id } = choice
      if (used.has(id)) continue
      used.add(id)
      const model = saved.get(id)
      const label = choice.name || parent.name
      items.push({
        key: id,
        id,
        label,
        selected: !!model,
        model: model
          ? { ...model }
          : {
              newznab_category_id: id,
              label,
              category_type: autoDetectType(id),
              language: [],
              resolution: [],
              platform: null,
            },
      })
    }
    if (items.length) groups.push({ key: parent.id, name: parent.name, items })
  }
  const remaining = selected.filter(
    (item) => !used.has(item.newznab_category_id) || saved.get(item.newznab_category_id) !== item,
  )
  if (remaining.length)
    groups.push({
      key: 'saved',
      items: remaining.map((model, index) => ({
        key: model.guid || index,
        id: model.newznab_category_id,
        label: model.label,
        model: { ...model },
        selected: true,
      })),
    })
  return groups
}
