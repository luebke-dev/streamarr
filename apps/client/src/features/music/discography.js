import { musicTags } from './musicTracks'

// Display order and the primary section for a release with several qualifiers.
// A live compilation belongs to Live, an EP of remixes belongs to Remixes.
const sections = new Map([
  ['Album', 'albums'],
  ['EP', 'eps'],
  ['Single', 'singles'],
  ['Live', 'live'],
  ['Soundtrack', 'soundtracks'],
  ['Remix', 'remixes'],
  ['Mixtape/Street', 'mixtapes'],
  ['DJ-mix', 'djMixes'],
  ['Compilation', 'compilations'],
  ['Demo', 'demos'],
  ['Broadcast', 'broadcasts'],
  ['Interview', 'interviews'],
  ['Audiobook', 'audiobooks'],
  ['Audio drama', 'audioDramas'],
  ['Spokenword', 'spokenWord'],
  ['Field recording', 'fieldRecordings'],
  ['Other', 'other'],
])

function releaseGroupId(item) {
  const links = Array.isArray(item.external_ids) ? item.external_ids : []
  return (
    item.musicbrainz_id ||
    musicTags(item).musicbrainz_album ||
    links.find((link) => link.provider === 'musicbrainz_album')?.external_id
  )
}

function titleKey(item) {
  return typeof item?.title === 'string'
    ? item.title.normalize('NFKC').trim().toLowerCase().replace(/[‐‑]/g, '-')
    : ''
}

function matchByTitle(candidates = [], album) {
  const year = String(album.release_date || '').slice(0, 4)
  const matches = candidates.filter((group) => {
    return !year || !group.release_date || String(group.release_date).startsWith(year)
  })
  if (matches.length === 1) return matches[0]
}

/** Keep the local identity, artwork and click target, even on a renamed album. */
export function artistAlbums(artist, albums, canImport) {
  const groups = musicTags(artist).release_groups
  if (!Array.isArray(groups)) return albums
  const byId = new Map()
  const byTitle = new Map()
  const used = new Set()
  for (const group of groups) {
    const title = titleKey(group)
    if (!title) continue
    const id = group.musicbrainz_id
    if (!id || byId.has(id)) continue
    byId.set(id, group)
    if (!byTitle.has(title)) byTitle.set(title, [])
    byTitle.get(title).push(group)
  }
  const local = albums.map((album) => {
    const id = releaseGroupId(album)
    // An explicit ID wins over names shared by different releases.
    const group = id ? byId.get(id) : matchByTitle(byTitle.get(titleKey(album)), album)
    if (!group) return album
    used.add(group)
    if (!group.release_type && !group.secondary_types?.length) return album
    return { ...album, release_type: group.release_type, secondary_types: group.secondary_types }
  })
  if (canImport) {
    for (const group of byId.values()) {
      if (!used.has(group)) local.push(group)
    }
  }
  return local
}

function sectionKey(album) {
  const tags = musicTags(album)
  const qualifiers = album.secondary_types ?? tags.secondary_types
  if (Array.isArray(qualifiers) && qualifiers.length) {
    for (const [type, key] of sections) {
      if (qualifiers.includes(type)) return key
    }
  }
  return sections.get(album.release_type || tags.release_type) || 'other'
}

export function artistReleaseRows(artist, albums, canImport) {
  const rows = new Map()
  for (const item of artistAlbums(artist, albums, canImport)) {
    const key = sectionKey(item)
    if (!rows.has(key)) rows.set(key, [])
    rows.get(key).push(item)
  }
  return [...sections.values()]
    .filter((key) => rows.has(key))
    .map((key) => ({ key, items: rows.get(key) }))
}
