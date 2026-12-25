import { expect, it } from 'vitest'
import { artistReleaseRows } from '../discography'

function group(id, type, qualifiers = []) {
  return {
    music_type: 'album',
    musicbrainz_id: id,
    title: id,
    release_type: type,
    secondary_types: qualifiers,
  }
}

function sections(groups, albums = [], admin = true) {
  const artist = { extra_data: JSON.stringify({ release_groups: groups }) }
  return artistReleaseRows(artist, albums, admin).map(({ key, items }) => [
    key,
    items.map((item) => item.guid || item.musicbrainz_id),
  ])
}

it('groups current MusicBrainz metadata once without empty rows', () => {
  const live = group('concert', 'Album', ['Compilation', 'Live'])
  expect(
    sections([
      live,
      group('ep', 'EP'),
      group('single', 'Single'),
      live,
      group('studio', 'Album'),
      group('beat', 'EP', ['Remix']),
      group('unknown', null),
      group('misc', 'New type'),
      group('radio', 'Broadcast'),
      group('series', 'Other', ['Audio drama']),
      group('mix', 'Album', ['Compilation', 'DJ-mix', 'Mixtape/Street']),
      { title: 'Collection', musicbrainz_id: 'archive', release_type: 'Compilation' },
      null,
      {},
      { title: 1, musicbrainz_id: 'invalid' },
    ]),
  ).toEqual([
    ['albums', ['studio']],
    ['eps', ['ep']],
    ['singles', ['single']],
    ['live', ['concert']],
    ['remixes', ['beat']],
    ['mixtapes', ['mix']],
    ['compilations', ['archive']],
    ['broadcasts', ['radio']],
    ['audioDramas', ['series']],
    ['other', ['unknown', 'misc']],
  ])
})

it('classifies existing renamed albums for every viewer without exposing suggestions', () => {
  const groups = [group('id', 'Album', ['Live']), group('unimported', 'Single')]
  const local = {
    guid: 'existing',
    title: 'Custom',
    poster_path: '/local',
    extra_data: '{"musicbrainz_album":"id"}',
  }
  const rows = artistReleaseRows({ extra_data: { release_groups: groups } }, [local], false)
  expect(rows).toHaveLength(1)
  expect(rows[0].key).toBe('live')
  expect(rows[0].items).toEqual([expect.objectContaining(local)])
  expect(local).not.toHaveProperty('release_type')
  expect(sections(groups, [local])).toEqual([
    ['singles', ['unimported']],
    ['live', ['existing']],
  ])
})

it('never assigns a namesake with another identifier or an ambiguous year', () => {
  const groups = ['1999', '2000'].map((year) => ({
    ...group(year, 'Album'),
    title: 'Same‐title',
    release_date: year,
  }))
  const album = { guid: 'local', title: 'same-title', extra_data: { release_type: 'EP' } }
  expect(sections(groups, [album])).toEqual([
    ['albums', ['1999', '2000']],
    ['eps', ['local']],
  ])
  const dated = { ...album, release_date: '2000-01-01' }
  expect(sections(groups, [dated])).toEqual([['albums', ['local', '1999']]])
  const linked = { ...dated, external_ids: [{ provider: 'musicbrainz_album', external_id: 'new' }] }
  expect(sections(groups, [linked])).toEqual([
    ['albums', ['1999', '2000']],
    ['eps', ['local']],
  ])
  expect(sections([], [{ guid: 'old', extra_data: { secondary_types: ['Soundtrack'] } }])).toEqual([
    ['soundtracks', ['old']],
  ])
})
