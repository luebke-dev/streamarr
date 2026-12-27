// The same library keeps its color in search, playback reports and the admin catalog.
export const libraryColors = Object.freeze({
  movies: '#AF9AFA',
  shows: '#60C6ED',
  music: '#F793BD',
  games: '#66DACA',
  books: '#F8BE70',
  audiobooks: '#C4DC78',
})

export const libraries = Object.keys(libraryColors)

export function libraryColor(key) {
  return Object.hasOwn(libraryColors, key)
    ? `var(--streamarr-library-${key}, ${libraryColors[key]})`
    : 'var(--accent)'
}

export function libraryBadgeStyle(key) {
  return {
    backgroundColor: libraryColor(key),
    color: `var(--streamarr-on-library-${key}, #000)`,
  }
}
