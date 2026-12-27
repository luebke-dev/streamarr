import { getSectionTypeOptions } from './sectionRegistry'

const contentTypes = {
  MOVIES: 'movie',
  SHOWS: 'episode',
  GAMES: 'game',
  MUSIC: 'music',
  BOOKS: 'book',
}

export function createSectionConfigOptions(t, layout) {
  const options = (group, values) =>
    Object.entries(values).map(([value, name]) => ({
      value,
      label: t('pageLayouts.' + group + '.' + name),
    }))
  const yesNo = (group, yes, no) => [
    { value: true, label: t('pageLayouts.' + group + '.' + yes) },
    { value: false, label: t('pageLayouts.' + group + '.' + no) },
  ]
  const libraries = layout.libraries
  return {
    labels: Object.fromEntries(
      [
        'maxRows',
        'studio',
        'container',
        'contentRating',
        'favoriteState',
        'playedState',
        'hasBackdrop',
      ].map((key) => [key, t('pageLayouts.' + key)]),
    ),
    library: layout.mediaType,
    games:
      libraries.some(({ type }) => type === 'GAMES') &&
      (!layout.mediaType || layout.mediaType === 'GAMES'),
    sectionTypeOptions: getSectionTypeOptions(t, layout),
    carouselSourceOptions: options('sourceTypes', {
      trending: 'trending',
      list: 'list',
      dynamic_search: 'dynamicSearch',
    }),
    contentTypeOptions: libraries.map(({ type, title }) => ({
      value: contentTypes[type],
      label: type === 'SHOWS' ? t('pageLayouts.contentTypes.episodes') : title,
    })),
    mediaTypeOptions: libraries.map(({ type, title }) => ({ value: type, label: title })),
    sortByOptions: options('sortFields', {
      'title.keyword': 'title',
      release_date: 'releaseDate',
      created_at: 'createdAt',
      updated_at: 'updatedAt',
    }),
    sortOrderOptions: options('sortOrders', { asc: 'asc', desc: 'desc' }),
    availabilityOptions: options('availability', { local: 'local', releases: 'releases' }),
    booleanOptions: yesNo('boolean', 'yes', 'no'),
    favoriteStateOptions: yesNo('favoriteStates', 'only', 'not'),
    playedStateOptions: yesNo('playedStates', 'only', 'not'),
  }
}
