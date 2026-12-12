import { describe, expect, it } from 'vitest'
import { demoAdapter, films } from 'src/services/demoLibrary'

async function request(path, method = 'get', params = {}) {
  return (await demoAdapter({ url: '/api/' + path, method, params })).data
}

describe('static guest', () => {
  it('starts as a guest and searches the sample library', async () => {
    expect((await request('auth/status')).user.guid).toBe('demo-guest')
    expect((await request('search', 'get', { q: 'SINTEL' })).hits).toEqual([films[1]])
    expect(await request('media/sintel/similar')).toEqual(films.filter((f) => f.guid !== 'sintel'))
  })

  it('only serves known titles from this origin', async () => {
    for (const { guid } of films) {
      expect((await request('play/' + guid)).direct_file_url).toBe(
        window.location.origin + '/demo/media/' + guid + '.mp4',
      )
    }
    expect(await request('play/unknown')).not.toHaveProperty('direct_file_url')
  })

  it('adds and removes favorites on the home page', async () => {
    const home = () => request('page-layouts/home')
    const toggle = () => request('favorites/movie/sintel', 'post')
    await toggle()
    expect((await home()).sections.at(-1).rendered_items).toEqual([films[1]])
    await toggle()
    expect((await home()).sections.some((s) => s.title === 'Favorites')).toBe(false)
  })
})
