export default {
  metadataEditor: {
    heading: 'Metadata',
    version: 'Language version',
    original: 'Original',
    lockHint: 'Edits are protected automatically. Unlock a field to allow future updates.',
    languageHint:
      'Locks only apply to this language. Empty fields fall back to the original on the detail page.',
    lockField: 'Lock {field}',
    unlockField: 'Unlock {field}',
    more: 'Additional details',
    artwork: 'Artwork',
    story: 'Story',
    updated: 'Metadata updated',
    translationFailed: 'The description translation could not be completed.',
    fields: {
      title: 'Title',
      original_title: 'Original title',
      description: 'Description',
      tagline: 'Tagline',
      release_date: 'Release date',
      genres: 'Genres',
      poster_path: 'Poster',
      backdrop_path: 'Backdrop',
      status: 'Production status',
      original_language: 'Original language',
      production_companies: 'Production companies',
      production_countries: 'Production countries',
      runtime: 'Runtime in minutes',
      budget: 'Budget in USD',
      revenue: 'Box office in USD',
      networks: 'Networks and streaming services',
      type: 'Series type',
      episode_type: 'Episode type',
      production_code: 'Production code',
      game_modes: 'Game modes',
      player_perspectives: 'Player perspectives',
      themes: 'Themes',
      summary: 'Summary',
      country: 'Country of origin',
      artist_type: 'Artist type',
      disambiguation: 'Disambiguation',
      release_type: 'Release type',
      secondary_types: 'Secondary types',
      label: 'Record label',
      artist: 'Artist',
      album_artist: 'Album artist',
      album: 'Album',
      birth_date: 'Date of birth',
      death_date: 'Date of death',
      alternate_names: 'Other names',
      author_names: 'Author names',
      publishers: 'Publishers',
      language: 'Language',
      narrator: 'Narrator',
      number_of_pages: 'Page count',
    },
  },
  // Media type specific
  game: {
    edition: 'Game edition',
    romVersion: 'ROM version',
    retryRoms: 'Retry loading ROMs',
    romSaveError: 'Could not save your ROM selection.',
    regions: {
      europe: 'Europe',
      usa: 'USA',
      japan: 'Japan',
      world: 'Worldwide',
      germany: 'Germany',
    },
    linkIGDB: 'Link',
    noMatch: 'No matches. Try the original title.',
    igdbUnavailable: 'IGDB is unavailable. Check your credentials in Metadata.',
    igdbConflict: 'The game or IGDB ID is already linked or locked.',
    searchIGDB: 'Search IGDB',
    searchForGames: 'Search for games',
  },
  show: {
    label: 'Show',
    firstAired: 'First Aired',
    lastAired: 'Last Aired',
    seasons: 'Seasons',
    season: 'Season',
    episodes: 'Episodes',
    episode: 'Episode',
  },
  movie: {
    label: 'Movie',
    releaseDate: 'Release Date',
  },
  artist: {
    popular: 'Popular tracks',
    mostPlayed: 'Your most played',
    showAll: 'Show all {count} tracks',
    showLess: 'Show less',
    wikipediaExcerpt: 'Excerpt from Wikipedia ({language})',
    discography: 'Discography',
    releases: {
      albums: 'Albums',
      eps: 'EPs',
      singles: 'Singles',
      live: 'Live recordings',
      soundtracks: 'Soundtracks',
      remixes: 'Remixes',
      mixtapes: 'Mixtapes',
      djMixes: 'DJ mixes',
      compilations: 'Compilations',
      demos: 'Demos',
      broadcasts: 'Broadcasts',
      interviews: 'Interviews',
      audiobooks: 'Audiobooks',
      audioDramas: 'Audio dramas',
      spokenWord: 'Spoken word',
      fieldRecordings: 'Field recordings',
      other: 'Other releases',
    },
    updated: 'Discography updated.',
    refreshFailed: 'Could not refresh the discography. Your existing albums are still available.',
  },
  album: {
    tracks: 'Tracks',
  },
  book: {
    label: 'Book',
  },
  // Movie Page
  moviePage: {
    // Error states
    backToMovies: 'Back to Movies',
    noPosterAvailable: 'No Poster Available',

    // Movie status
    released: 'Released',
    upcoming: 'Upcoming',
    unknownStatus: 'Unknown',

    // Actions
    play: 'Play',
    addToList: 'Add to List',
    autoDownload: 'Auto Download',
    searchReleases: 'Search Releases',
    back: 'Back',
    download: 'Download',
    details: 'Details',

    // Sections
    overview: 'Overview',
    availableReleases: 'Available Releases',
    releasesFound: '{count} release found | {count} releases found',
    movieFiles: 'Movie Files',
    filesAvailable: '{count} file available | {count} files available',

    // No releases state
    noReleasesFound: 'No releases found',
    noReleasesHint: 'Search for releases to find download options for this movie.',
    searchForReleases: 'Search for Releases',
    loadingReleases: 'Loading releases...',

    // No files state
    noFilesFound: 'No files found',
    noFilesHint: 'No movie files are currently available for this movie.',

    // Table columns
    title: 'Title',
    score: 'Score',
    quality: 'Quality',
    size: 'Size',
    source: 'Source',
    links: 'Links',
    actions: 'Actions',
    unknown: 'Unknown',

    // Add to list dialog
    addToListTitle: 'Add "{title}" to List',
    loadingLists: 'Loading your lists...',
    noListsAvailable: 'No lists available',
    createListFirst: 'Create a list first to add items to it.',
    createNewList: 'Create New List',
    selectList: 'Select which list you want to add this item to:',
    searchLists: 'Search lists...',
    items: 'items',
    noListsMatching: 'No lists found matching "{query}"',
    cancel: 'Cancel',

    // Tooltips
    playTooltip: 'Play movie',
    addToListTooltip: 'Add to a list',
    autoDownloadTooltip: 'Automatically download best release',
    searchReleasesTooltip: 'Search for available releases',
    backTooltip: 'Back to movies',
    downloadTooltip: 'Download this release',
    detailsTooltip: 'View release details',
    playFileTooltip: 'Play this file',
    fileDetailsTooltip: 'View file details',

    // Favorites
    addToFavorites: 'Add to Favorites',
    removeFromFavorites: 'Remove from Favorites',
    markPlayed: 'Mark Watched',
    markUnplayed: 'Mark Unwatched',
    addedToFavorites: 'Added to favorites',
    removedFromFavorites: 'Removed from favorites',
    favoriteError: 'Error updating favorites',
    failedToUpdateFavorites: 'Failed to update favorites',
    myFavorites: 'My Favorites',
    noFavoritesYet: 'No favorites yet. Click the heart icon on movies or shows to add them here.',

    // Quality warnings
    lowQualityWarningTitle: 'Warning: Low Quality',
    lowQualityFileWarning:
      'This file is a CAM or Telesync version with typically poor video and audio quality. Do you want to proceed anyway?',
    lowQualityReleasesWarning:
      'Only CAM or Telesync releases are available for this movie. These typically have poor video and audio quality. Do you want to proceed anyway?',
    lowQualityCancel: 'Cancel',
    lowQualityProceed: 'Play Anyway',
  },
  // Media Detail (unified)
  mediaDetail: {
    resume: 'Resume',
    remainingMinutes: '{count} min left',
    manageMedia: 'Manage media',
    noEpisodes: 'No episodes available',
    retryEpisodes: 'Retry loading episodes',
    seasonDetails: 'Season details',
    download: 'Save to device',
    removeDownload: 'Delete download',
    downloading: 'Downloading … {percent} %',
    downloadQueued: 'Preparing …',
    downloadFailed: 'Download failed',
    playOffline: 'Play offline',
    hideRecommendation: 'Not interested',
    undoRecommendation: 'Allow recommendations again',
    nextDownload: 'Download upcoming episodes on unmetered Wi-Fi',
    downloadCount: 'Episodes ahead',
    downloadSpace: 'Storage limit (GB)',
    downloadCleanup: 'Remove automatically downloaded episodes after playback',
    emptyDownloads: 'No downloads available',
    downloadReady: 'Available on this device',
    notifyWhenAvailable: 'Notify when available',
    watching: 'Watching',
    searchingReleases: 'Searching releases...',
    filesUpdated: 'Files updated',
    externalLinks: 'External Links',
    subtitles: 'Subtitles',
    lyrics: 'Lyrics',
    artwork: 'Artwork',
    language: 'Language',
    provider: 'Provider',
    syncedLyrics: 'Synced lyrics',
    plainLyrics: 'Plain lyrics',
    imageType: 'Image Type',
    poster: 'Poster',
    backdrop: 'Backdrop',
    uploadArtwork: 'Upload artwork',
    gameStreaming: 'Game profile',
    runtime: 'Runner or launcher',
    sharedRuntimeHint:
      'Games using this profile share a data directory for each user. For a collection with one launcher, select this profile for every title.',
    runtimeHint: 'Leave blank for automatic runner selection.',
    appRef: 'Launch target',
    appRefHint: 'The launch template uses this value as the target, such as a Steam app ID.',
    dockerImage: 'Docker image',
    dockerImageOverrideHint: 'Override the runner image for this game',
    defaultSteam: 'Steam default',
    defaultRuntime: 'Default',
    defaultSteamImage: 'Leave empty to use the Steam default image.',
    streamingSettingsSaved: 'Game streaming settings saved',
    streamingSettingsSaveFailed: 'Failed to save game streaming settings',
    invalidDockerImage: 'Invalid Docker image reference',
  },
  // Show Page
  showPage: {
    // Error states
    backToShows: 'Back to Shows',
    noPosterAvailable: 'No Poster Available',

    // Show status
    unknown: 'Unknown',
    tba: 'TBA',
    toBeAnnounced: 'To be announced',
    endedYear: 'Ended {year}',
    lastAiredYear: 'Last aired {year}',

    // Actions
    watch: 'Watch',
    addToList: 'Add to List',
    autoDownload: 'Auto-Download',
    back: 'Back to Shows',

    // Sections
    overview: 'Overview',
    seasons: 'Seasons',
    showDetails: 'Show Details',
    episodes: '{count} episode | {count} episodes',
    season: 'Season {number}',

    // Details
    firstAirDate: 'First Air Date',
    lastAirDate: 'Last Air Date',
    originalTitle: 'Original Title',
    tmdbId: 'TMDB ID',
    added: 'Added',
    startedBy: 'Started by',
    lastUpdated: 'Last Updated',
    lastSearchedAt: 'Last searched at',
    lastMetadataUpdate: 'Last Metadata update',

    // Notifications
    noSeasonsAvailable: 'No seasons available for this show',
    noSeasonsFound: 'No seasons found for this show',
    noEpisodesAvailable: 'No episodes available in the first season',
    noEpisodesFound: 'No episodes found in the first season',
    failedToStartPlayback: 'Failed to start show playback',
    addedToList: '"{title}" added to your list',
    addedToFavorites: '"{title}" added to favorites',
    removedFromFavorites: '"{title}" removed from favorites',
    failedToUpdateFavoriteStatus: 'Failed to update favorite status',
    autoDownloadInitiated: 'Auto-download initiated for "{title}"',
    failedToInitiateAutoDownload: 'Failed to initiate auto-download',
    downloadQueued: 'Download queued for "{title}"',
    failedToQueueDownload: 'Failed to queue download',
    startDownload: 'Start download',
    releaseHasNoLinks: 'This release has no download links',
    noDownloadsFound: 'No downloads found',
    status: 'Status',
    progress: 'Progress',
    metadataRefreshQueued: 'Metadata refresh queued for "{title}"',
    failedToRefreshMetadata: 'Failed to refresh metadata',
    noShowIdProvided: 'No show ID provided',
    failedToLoadShowDetails: 'Failed to load show details',
  },
  // Episode Page
  episodePage: {
    // Error states
    backToSeason: 'Back to Season',
    noImageAvailable: 'No Image Available',

    // Status
    comingSoon: 'Coming Soon',
    unknown: 'Unknown',

    // Actions
    watchEpisode: 'Watch Episode',
    autoDownload: 'Auto Download',
    searchReleases: 'Search Releases',
    backToSeasonBtn: 'Back to Season',

    // Navigation
    previousEpisode: 'Previous Episode',
    nextEpisode: 'Next Episode',

    // Sections
    episodeOverview: 'Episode Overview',
    episodeFiles: 'Episode Files',
    filesAvailable: '{count} file available | {count} files available',
    availableReleases: 'Available Releases',
    releasesFound: '{count} release found | {count} releases found',
    lastSearched: 'Last searched: {time}',

    // No files state
    noFilesAvailable: 'No files available for this episode',
    noFilesAvailableShort: 'No files available',
    loadingFiles: 'Loading files...',

    // No releases state
    noReleasesFound: 'No releases found',
    noReleasesHint: 'Search for releases to find download options for this episode.',
    searchForReleases: 'Search for Releases',
    loadingReleases: 'Loading releases...',

    // Real-time updates
    releasesUpdated: 'Releases updated',
    filesUpdated: 'Files updated',

    // Table columns
    resolution: 'Resolution',
    codec: 'Codec',
    size: 'Size',
    duration: 'Duration',
    actions: 'Actions',
    quality: 'Quality',
    source: 'Source',
    score: 'Score',
    indexer: 'Indexer',

    // Tooltips
    probeFile: 'Probe File (refresh metadata)',
    deleteFile: 'Delete File',
    downloadRelease: 'Download this release',

    // Delete dialog
    deleteFileTitle: 'Delete File',
    deleteFileMessage: 'Do you really want to delete this file?',
    deleteFromDisk: 'Also delete physical file from disk',
    cancel: 'Cancel',
    delete: 'Delete',
  },
  seasonPage: {
    // Error states
    backToShow: 'Back to Show',
    noPosterAvailable: 'No Poster Available',

    // Season title
    seasonTitle: 'Season {number}',

    // Chips
    episodes: '{count} Episode | {count} Episodes',

    // Actions
    watchSeason: 'Watch Season',
    downloadSeason: 'Download Season',
    backToShowBtn: 'Back to Show',

    // Navigation
    previousSeason: 'Previous Season',
    nextSeason: 'Next Season',

    // Sections
    seasonOverview: 'Season Overview',
    episodesSection: 'Episodes',
    seasonInformation: 'Season Information',

    // Episode card
    comingSoon: 'Coming Soon',
    releasesIn: 'Releases {time}',
    noDescription: 'No description available for this episode.',
    play: 'Play',
    episodeDetails: 'Episode Details',

    // Sidebar info
    firstAired: 'First Aired',
    episodesCount: 'Episodes',
    status: 'Status',
    available: 'Available',

    // Relative dates
    tomorrow: 'tomorrow',
    inDays: 'in {count} day | in {count} days',
    inWeeks: 'in {count} week | in {count} weeks',
    inMonths: 'in {count} month | in {count} months',
    inYears: 'in {count} year | in {count} years',
  },
  // Favorites page
  favorites: {
    title: 'My Favorites',
    monitoredTooltip: 'Monitored — auto-downloading & upgrading',
    drawerTitle: 'Favorites',
    filterAll: 'All',
    empty: 'No favorites yet. Click the heart icon on any item to add it here.',
    loadError: 'Failed to load favorites',
  },
  trailersPage: {
    watch: 'Watch trailer',
    preparing: 'Preparing trailer…',
    unavailable: 'This trailer is currently unavailable.',
    title: 'Trailers',
    mediaType: 'Media type',
    search: 'Search trailers',
    empty: 'No trailers found',
    trailerCount: '{count} trailer | {count} trailers',
  },
  // Movies page specific translations
  moviesPage: {
    // Hero carousel
    trendingNow: 'Trending Now',
    watchNow: 'Watch Now',
    noTrendingMovies: 'No trending movies available',

    // Sections
    continueWatching: 'Continue Watching',
    favorites: 'My Favorites',
    noFavorites: 'No favorite movies yet. Click the heart icon on a movie to add it here.',
    trending: 'Trending',
    seeAll: 'See All',

    // Placeholders
    continueWatchingPlaceholder: 'Continue watching placeholder',
    noMoviesInGenre: 'No movies available in {genre}',

    // Search
    searchMovies: 'Search Movies',
    searchPlaceholder: 'Search for movies...',
    search: 'Search',
    cancel: 'Cancel',

    // Notifications
    viewingTrendingList: 'Viewing full trending movies list',
    viewingGenreMovies: 'Viewing all movies in {genre} genre',
    searchingFor: 'Searching for: {query}',

    // Loading and errors
    failedToLoadGenres: 'Failed to load genres',

    // Misc
    tba: 'TBA',
    moreInfo: 'More Info',
  },
  // Shows page specific translations
  showsPage: {
    // Hero carousel
    trendingNow: 'Trending Now',
    watchNow: 'Watch Now',
    noTrendingShows: 'No trending shows available',

    // Sections
    continueWatching: 'Continue Watching',
    trending: 'Trending',
    seeAll: 'See All',

    // Placeholders
    continueWatchingPlaceholder: 'Continue watching placeholder',
    noShowsInGenre: 'No shows available in {genre}',
    noFavoriteShows: 'No favorite shows yet. Click the heart icon on shows to add them here.',

    // Search
    searchShows: 'Search Shows',
    searchPlaceholder: 'Search for shows...',
    search: 'Search',
    cancel: 'Cancel',

    // Notifications
    viewingTrendingList: 'Viewing full trending shows list',
    viewingGenreShows: 'Viewing all shows in {genre} genre',
    searchingFor: 'Searching for: {query}',

    // Loading and errors
    failedToLoadGenres: 'Failed to load genres',

    // Misc
    tba: 'TBA',
    moreInfo: 'More Info',
  },
  // Games page
  gamesPage: {
    trendingNow: 'Trending Now',
    play: 'Play',
    moreInfo: 'More Info',
    noTrending: 'No trending games available',
    noFavorites: 'No favorite games yet. Click the heart icon on games to add them here.',
    seeAll: 'See All',
    noItemsInGenre: 'No games available in {genre}',
    failedToLoadGenres: 'Failed to load genres',
    viewingGenre: 'Viewing all games in {genre} genre',
  },
  // Music page
  musicPage: {
    trendingNow: 'Trending Now',
    play: 'Play',
    moreInfo: 'More Info',
    noTrending: 'No trending music available',
    noFavorites: 'No favorite music yet. Click the heart icon on music to add it here.',
    seeAll: 'See All',
    noItemsInGenre: 'No music available in {genre}',
    failedToLoadGenres: 'Failed to load genres',
    viewingGenre: 'Viewing all music in {genre} genre',
  },
  // Books page
  booksPage: {
    trendingNow: 'Trending Now',
    play: 'Read',
    moreInfo: 'More Info',
    noTrending: 'No trending books available',
    noFavorites: 'No favorite books yet. Click the heart icon on books to add them here.',
    seeAll: 'See All',
    noItemsInGenre: 'No books available in {genre}',
    failedToLoadGenres: 'Failed to load genres',
    viewingGenre: 'Viewing all books in {genre} genre',
  },
  // Index page specific translations
  indexPage: {
    // Hero carousel
    trendingNow: 'Trending Now',
    watchNow: 'Watch Now',
    continueWatching: 'Continue Watching',
    trending: 'Trending',
    seeAll: 'See All',

    // Search
    searchContent: 'Search Content',
    cancel: 'Cancel',
    search: 'Search',
    searchPlaceholder: 'Search for movies, shows, games...',
    clearSearch: 'Clear search',
    closeSearch: 'Close search',

    // Placeholders and empty states
    noTrendingContent: 'No trending content available',
    continueWatchingPlaceholder: 'No content to continue watching',
    noContentInGenre: 'No content available in this genre',

    // Status messages
    viewingTrendingList: 'Viewing trending content',
    viewingGenreContent: 'Viewing content by genre',
    searchingFor: 'Searching for: {query}',

    // Error messages
    failedToLoadGenres: 'Failed to load genres',

    // Misc
    moreInfo: 'More Info',
  },
  // Person / filmography page
  person: {
    movies: 'Movies',
    shows: 'TV Shows',
    info: 'Info',
    biography: 'Biography',
    loadFailed: 'This person could not be loaded.',
    creditsFailed: 'The filmography could not be loaded.',
    importFailed: 'The filmography could not be updated.',
    noCredits: 'No filmography available yet.',
    loadingCredits: 'Loading filmography...',
    refreshFilmography: 'Refresh',
    importingFilmography: 'Importing filmography...',
    departments: {
      Acting: 'Acting',
      Directing: 'Directing',
      Writing: 'Writing',
      Production: 'Production',
      Camera: 'Camera',
      Editing: 'Editing',
      Sound: 'Sound',
      Art: 'Art',
      'Costume & Make-Up': 'Costume & Make-Up',
      'Visual Effects': 'Visual Effects',
      Lighting: 'Lighting',
      Creator: 'Creator',
    },
  },
  recs: {
    for_you: 'For you',
    top_picks: 'Top picks for you',
    because_you_watched: 'Because you watched {title}',
    friends_watching: 'Friends are watching',
    friends_watched_by: 'Watched by {names}',
    friends_and_n_more: '{name} and {count} more',
    similar_to: 'Similar to {title}',
    movie_collection: 'Movie collection',
    trending_for_you: 'Trending for you',
  },
  // List Page
  listPage: {
    backToLists: 'Back to Lists',
    list: 'List',
    playlist: 'Playlist',
    view: 'View',
    gridView: 'Poster view',
    listView: 'List view',
    episode: 'Episode',
    audiobook: 'Audiobook',
    editList: 'Edit List',
    deleteList: 'Delete List',
    like: 'Like',
    playPlaylist: 'Play playlist',
    playlistEmpty: 'Playlist is empty',
    failedToPlayPlaylist: 'Failed to play playlist',
    noItems: 'No items in this list',
    noItemsDesc: 'Open a title and select “{action}”.',
    removeFromList: 'Remove from list',
    public: 'Public',
    private: 'Private',
    unlisted: 'Unlisted',
    userList: 'User List',
    systemList: 'System List',
    byUser: 'by {name}',
    movie: 'Movie',
    tvShow: 'TV Show',
    game: 'Game',
    unknown: 'Unknown',
    unknownItem: 'Unknown Item',
    noListIdProvided: 'No list ID provided',
    failedToLoadList: 'Failed to load list details',
    failedToLoadItems: 'Failed to load list items',
    editListTitle: 'Edit List',
    listName: 'Name',
    listNameRequired: 'Name is required',
    listDescription: 'Description',
    listVisibility: 'Visibility',
    listTags: 'Tags',
    listTagsHint: 'Comma-separated tags',
    translations: 'Translations',
    save: 'Save',
    listUpdated: 'List updated successfully',
    failedToUpdateList: 'Failed to update list',
    listLiked: 'List liked!',
    failedToLikeList: 'Failed to like list',
    itemRemoved: 'Item removed from list',
    failedToRemoveItem: 'Failed to remove item',
    deleteListTitle: 'Delete List',
    deleteListConfirm: 'Are you sure you want to delete "{name}"? This action cannot be undone.',
    deleteBtn: 'Delete',
    listDeleted: 'List "{name}" deleted successfully',
    failedToDeleteList: 'Failed to delete list',
  },
}
