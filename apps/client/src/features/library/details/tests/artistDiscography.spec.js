import { flushPromises, mount } from '@vue/test-utils'
import { expect, it, vi } from 'vitest'
import MediaChildrenSection from '../MediaChildrenSection.vue'
import ArtistBiographySource from 'src/features/music/ArtistBiographySource.vue'

const { topTracks } = vi.hoisted(() => ({ topTracks: vi.fn().mockResolvedValue(null) }))
vi.mock('src/features/library/mediaApi', () => ({ getArtistTopTracks: topTracks }))

const global = {
  mocks: { $t: (key, values) => key + (values?.language || '') },
  stubs: {
    PosterCard: {
      props: ['type', 'title', 'couchId'],
      template: '<button :class="type" :data-key="couchId">{{title}}</button>',
    },
  },
}

it('keeps local album targets and disambiguates catalog cards in the same row', async () => {
  const local = {
    guid: 'saved',
    media_type: 'ALBUMS',
    title: 'Concert',
    extra_data: { musicbrainz_album: 'live' },
  }
  const releases = ['live', 'studio1', 'studio2'].map((id) => ({
    type: 'music',
    music_type: 'album',
    title: 'North',
    musicbrainz_id: id,
    release_type: 'Album',
    secondary_types: id === 'live' ? ['Live'] : [],
  }))
  const view = mount(MediaChildrenSection, {
    global,
    props: {
      isArtist: true,
      canImport: true,
      children: [local],
      formatTrackDuration: String,
      mediaItem: { guid: 'artist', extra_data: { release_groups: releases } },
    },
  })
  expect(view.findAll('h4').map((heading) => heading.text())).toEqual([
    'artist.releases.albums',
    'artist.releases.live',
  ])
  const buttons = view.findAll('button.album')
  expect(buttons.map((b) => b.attributes('data-key'))).toEqual([
    'mb-album-studio1',
    'mb-album-studio2',
    'saved',
  ])
  await buttons[0].trigger('click')
  await buttons[2].trigger('click')
  expect(view.emitted('view-child')[0][0]).toMatchObject(releases[1])
  expect(view.emitted('view-child')[1][0]).toMatchObject(local)
  await view.setProps({ canImport: false })
  expect(view.findAll('.discography-row')).toHaveLength(1)
  expect(view.get('button.album').text()).toBe('Concert')
  await view.setProps({ children: [] })
  expect(view.find('section').exists()).toBe(false)
  view.unmount()
})

it('links only an attributed article, using its verified numeric page ID', async () => {
  const tags = {
    metadata_provenance: { description: 'wikipedia' },
    artist_biography: { language: 'de', page_id: 55 },
  }
  const view = mount(ArtistBiographySource, {
    global,
    props: { artist: { extra_data: JSON.stringify(tags) } },
  })
  expect(view.findAll('a').map((a) => a.attributes('href'))).toEqual([
    'https://de.wikipedia.org/?curid=55',
    'https://creativecommons.org/licenses/by-sa/4.0/',
  ])
  expect(view.text()).toContain('DE')
  for (const record of [
    { ...tags, metadata_provenance: { description: 'manual' } },
    { ...tags, artist_biography: { language: 'evil.example/', page_id: 55 } },
    { ...tags, artist_biography: { language: 'en', page_id: '1&other' } },
  ]) {
    await view.setProps({ artist: { extra_data: record } })
    expect(view.find('a').exists()).toBe(false)
  }
  view.unmount()
})

it('shares the album list, shows five rows, and plays the whole ranking in order', async () => {
  const songs = Array.from({ length: 19 }, (_, i) => ({
    guid: 'song-' + i,
    title: 'Title ' + (i + 1),
    parent_guid: 'record',
    media_type: 'SONGS',
    availability_status: 'available',
    sequence_number: 50 + i,
  }))
  topTracks.mockResolvedValueOnce({ source: 'listenbrainz', tracks: songs })
  const view = mount(MediaChildrenSection, {
    global,
    props: {
      isArtist: true,
      mediaItem: { guid: 'artist' },
      children: [{ guid: 'record', media_type: 'ALBUMS', title: 'Example' }],
      formatTrackDuration: () => '3:40',
    },
  })
  await flushPromises()
  expect(view.text()).toContain('artist.popular')
  expect(view.text()).toContain('ListenBrainz')
  expect(view.findAll('.track-item')).toHaveLength(5)
  expect(view.get('.track-number').text()).toBe('1')
  expect(view.get('.track-item').text()).toContain('Example')
  await view.findAll('.track-item')[2].trigger('click')
  expect(view.emitted('play-track')).toEqual([[songs[2], songs]])
  await view.get('[aria-expanded]').trigger('click')
  expect(view.findAll('.track-item')).toHaveLength(19)
  await view.get('[aria-expanded]').trigger('click')
  expect(view.findAll('.track-item')).toHaveLength(5)
  let respond
  topTracks.mockImplementationOnce(() => new Promise((resolve) => (respond = resolve)))
  await view.setProps({ mediaItem: { guid: 'other' } })
  expect(view.findAll('.track-item')).toHaveLength(0)
  topTracks.mockResolvedValueOnce({ source: 'personal', tracks: songs.slice(0, 1) })
  await view.setProps({ mediaItem: { guid: 'last' } })
  respond({ source: 'listenbrainz', tracks: songs })
  await flushPromises()
  expect(view.text()).toContain('artist.mostPlayed')
  expect(view.text()).not.toContain('ListenBrainz')
  expect(view.findAll('.track-item')).toHaveLength(1)
  expect(view.find('[aria-expanded]').exists()).toBe(false)
  topTracks.mockRejectedValueOnce(new Error('offline'))
  await view.setProps({ mediaItem: { guid: 'offline' } })
  await flushPromises()
  expect(view.find('.track-item').exists()).toBe(false)
  expect(view.find('.discography-row').exists()).toBe(true)
  view.unmount()
})
