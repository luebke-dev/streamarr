// Match only stable IDs, scoped to the kind of work. A title alone is ambiguous.
export function mergeSearchHits(previous, hits) {
  const rows = []
  const indices = new Map()
  for (const hit of [...previous, ...hits]) {
    const kind = String(hit.music_type || hit.type || hit.media_type || '').toLowerCase()
    const keys = [
      'id',
      'guid',
      'tmdb_id',
      'spotify_id',
      'musicbrainz_id',
      'igdb_id',
      'openlibrary_id',
      'isbn',
    ]
      .filter((field) => hit[field] && (kind || field === 'guid'))
      .map((field) => (field === 'guid' ? 'guid:' + hit.guid : [kind, field, hit[field]].join(':')))
    const index = keys.map((key) => indices.get(key)).find((i) => i !== undefined) ?? rows.length
    if (
      !rows[index] ||
      (!rows[index].in_library && hit.in_library) ||
      (!rows[index].id && !rows[index].guid && (hit.id || hit.guid))
    )
      rows[index] = hit
    for (const key of keys) indices.set(key, index)
  }
  return rows
}
