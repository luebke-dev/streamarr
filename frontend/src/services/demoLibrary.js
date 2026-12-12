const guest = { guid: 'demo-guest', first_name: 'Demo', last_name: 'Guest', ui_language: 'en-US' }
const media = (name) => new URL('/demo/media/' + name, window.location.origin).href

export const films = [
  [
    'caminandes-2',
    'Caminandes: Gran Dillama',
    2013,
    'Comedy',
    'A hungry llama spots a patch of green grass just beyond an electric fence in Patagonia.',
  ],
  [
    'sintel',
    'Sintel',
    2010,
    'Fantasy',
    'A young traveler crosses a frozen wilderness in search of the dragon she once rescued.',
  ],
  [
    'big-buck-bunny',
    'Big Buck Bunny',
    2008,
    'Comedy',
    'A gentle rabbit has had enough of three mischievous woodland bullies.',
  ],
  [
    'tears-of-steel',
    'Tears of Steel · Teaser',
    2012,
    'Science Fiction',
    'In a future Amsterdam, a group of survivors tries to avert a robot uprising by recreating a moment from the past.',
  ],
  [
    'elephants-dream',
    'Elephants Dream · Teaser',
    2006,
    'Animation',
    'Two explorers with very different ideas of reality wander through a vast, mysterious machine.',
  ],
].map(([guid, title, year, genre, description]) => ({
  guid,
  id: guid,
  title,
  description,
  overview: description,
  media_type: 'MOVIES',
  type: 'movie',
  in_library: true,
  availability_status: 'available',
  genres: [genre],
  release_date: String(year),
  year,
  poster_path: media(guid + '-poster.webp'),
  backdrop_path: media(guid + '.webp'),
}))

const favorites = new Set()
const history = new Map()

function layout() {
  const section = (section_type, title, rendered_items, order_index) => ({
    guid: 'demo-' + order_index,
    is_enabled: true,
    section_type,
    title,
    order_index,
    config: {},
    rendered_items,
  })
  const sections = [
    section('hero_carousel', 'Featured', films.slice(0, 3), 0),
    section('latest_items', 'Blender Open Movies', films, 1),
  ]
  if (favorites.size)
    sections.push(
      section(
        'latest_items',
        'Favorites',
        films.filter((item) => favorites.has(item.guid)),
        2,
      ),
    )
  return { slug: 'home', guid: 'guest-library', sections }
}

function respond({ url, method, data, params }) {
  const path = url.split('?')[0].replace(/\/$/, '')
  const [, , resource, id, action] = path.split('/')
  const item = films.find((film) => film.guid === id)
  const body = typeof data === 'string' ? JSON.parse(data) : data
  if (path === '/api/auth/status') return { authenticated: true, user: guest }
  if (path === '/api/auth/refresh') return { access_token: 'offline-demo' }
  if (path === '/api/auth/me') return guest
  if (path === '/api/install/status') return { installed: true, has_users: true }
  if (path.endsWith('/libraries')) return [{ type: 'MOVIES', enabled: true }]
  if (resource === 'page-layouts') return layout()
  if (resource === 'media' && item) {
    if (action === 'availability') return { status: 'available' }
    if (action === 'similar') return films.filter((film) => film !== item)
    if (!action) return item
  }
  if (resource === 'search') {
    const query = String(body?.query || params?.q || params?.query || '')
      .trim()
      .toLowerCase()
    const hits = films.filter((film) => film.title.toLowerCase().includes(query))
    return { hits, items: hits, total: hits.length, page: 1, total_pages: 1, source: 'library' }
  }
  if (resource === 'play' && item) {
    return {
      status: 'ready',
      direct_play: true,
      duration: item.duration,
      direct_file_url: media(item.guid + '.mp4'),
    }
  }
  if (resource === 'favorites' && films.some((film) => film.guid === action)) {
    if (method === 'post') {
      if (!favorites.delete(action)) favorites.add(action)
    }
    return { is_favorited: favorites.has(action), monitored: false }
  }
  if (resource === 'viewing-history') {
    if (item && method === 'post')
      history.set(id, { ...body, progress_seconds: body.position_seconds })
    const last = history.get(params?.content_guid)
    return { items: last ? [last] : [] }
  }
  return { items: [], total: 0 }
}

export async function demoAdapter(config) {
  return { data: respond(config), status: 200, statusText: 'OK', headers: {}, config }
}
