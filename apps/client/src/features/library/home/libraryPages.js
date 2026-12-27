const libraryIcons = {
  MOVIES: 'mdi-movie',
  SHOWS: 'mdi-television-classic',
  MUSIC: 'mdi-music',
  GAMES: 'mdi-gamepad-variant',
  BOOKS: 'mdi-book-open-page-variant',
}

// Settings and navigation must agree on which library pages this account can open.
export function libraryPages(settings, allowed, t) {
  if (!settings.availableLibrariesLoaded) return []
  return (settings.availableLibraries ?? [])
    .filter(({ type, enabled }) => enabled && (!allowed?.length || allowed.includes(type)))
    .map(({ type }) => ({
      type,
      title: t(type.toLowerCase()),
      icon: libraryIcons[type] || 'mdi-folder',
      link: '/' + type.toLowerCase(),
    }))
}
