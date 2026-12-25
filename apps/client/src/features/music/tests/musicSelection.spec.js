import { beforeEach, expect, it, vi } from 'vitest'
import { resolveMediaSelection } from 'src/features/library/mediaService'
import { useMediaTypeMapping } from 'src/features/library/useMediaTypeMapping'
import { mergeSearchHits } from 'src/features/search/mergeSearchHits'
import { artistAlbums } from 'src/features/music/discography'

const api = vi.hoisted(() => ({ post: vi.fn() }))
vi.mock('src/shared/api/client', () => ({ api }))

beforeEach(() => {
  api.post.mockReset().mockResolvedValue({ data: { guid: 'selected' } })
})

it('uses local music directly and imports only the chosen recording with its edition', async () => {
  const song = {
    type: 'music',
    music_type: 'track',
    musicbrainz_id: 'recording',
    release_mbid: 'edition',
    album_mbid: 'album',
  }
  expect(await resolveMediaSelection({ ...song, id: 'local', in_library: true })).toBe('local')
  expect(await resolveMediaSelection({ ...song, guid: 'existing' })).toBe('existing')
  expect(api.post).not.toHaveBeenCalled()
  expect(await resolveMediaSelection(song)).toBe('selected')
  expect(api.post).toHaveBeenCalledWith(
    '/api/search/get-or-import',
    {
      media_type: 'SONGS',
      musicbrainz_id: 'recording',
      release_mbid: 'edition',
      album_mbid: 'album',
    },
    undefined,
  )
})

it('keeps artists, albums and tracks distinct even with identical titles', () => {
  const rows = ['artist', 'album', 'track'].map((music_type) => ({
    music_type,
    musicbrainz_id: 'one',
    type: 'music',
    title: 'One',
  }))
  expect(new Set(rows.map(useMediaTypeMapping().getResultKey)).size).toBe(3)
  expect(mergeSearchHits(rows, [rows[1], { ...rows[2], id: 'song', in_library: true }])).toEqual([
    rows[0],
    rows[1],
    { ...rows[2], id: 'song', in_library: true },
  ])
})

it('lists local albums first and only offers unimported albums to authorized viewers', async () => {
  const albums = [{ guid: 'local', title: 'First', release_date: '1990-02-01' }]
  const archive = { musicbrainz_id: 'archive', title: 'First', release_date: '2010' }
  const optional = { musicbrainz_id: 'optional', title: 'Second' }
  const artist = {
    extra_data: JSON.stringify({
      release_groups: [
        { musicbrainz_id: 'same', title: 'First', release_date: '1990' },
        archive,
        archive,
        optional,
      ],
    }),
  }
  expect(artistAlbums(artist, albums, false)).toEqual(albums)
  expect(artistAlbums(artist, albums, true)).toEqual([...albums, archive, optional])
  expect(await resolveMediaSelection(optional)).toBe('selected')
  expect(api.post).toHaveBeenCalledWith(
    '/api/search/get-or-import',
    {
      media_type: 'MUSIC',
      musicbrainz_id: 'optional',
    },
    undefined,
  )
})

it('imports the selected artist by ID and allows time for metadata lookup', async () => {
  await resolveMediaSelection({ type: 'music', music_type: 'artist', musicbrainz_id: 'artist-key' })
  expect(api.post).toHaveBeenLastCalledWith(
    '/api/search/get-or-import',
    { media_type: 'ARTISTS', musicbrainz_id: 'artist-key' },
    { timeout: 30000 },
  )
})
