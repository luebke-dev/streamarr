export default {
  metadataEditor: {
    heading: 'Metadaten',
    version: 'Sprachfassung',
    original: 'Original',
    lockHint:
      'Änderungen werden automatisch geschützt. Öffne das Schloss, damit neue Metadaten das Feld wieder aktualisieren dürfen.',
    languageHint:
      'Die Sperren gelten nur für diese Sprache. Leere Felder zeigen auf der Detailseite das Original.',
    lockField: '{field} schützen',
    unlockField: '{field} entsperren',
    more: 'Weitere Angaben',
    artwork: 'Bilder',
    story: 'Handlung',
    updated: 'Metadaten aktualisiert',
    translationFailed: 'Die Übersetzung der Beschreibung konnte nicht abgeschlossen werden.',
    fields: {
      title: 'Titel',
      original_title: 'Originaltitel',
      description: 'Beschreibung',
      tagline: 'Kurztext',
      release_date: 'Erscheinungsdatum',
      genres: 'Genres',
      poster_path: 'Poster',
      backdrop_path: 'Hintergrundbild',
      status: 'Produktionsstatus',
      original_language: 'Originalsprache',
      production_companies: 'Produktionsfirmen',
      production_countries: 'Produktionsländer',
      runtime: 'Laufzeit in Minuten',
      budget: 'Budget in US-Dollar',
      revenue: 'Einspielergebnis in US-Dollar',
      networks: 'Sender und Streamingdienste',
      type: 'Serientyp',
      episode_type: 'Folgentyp',
      production_code: 'Produktionscode',
      game_modes: 'Spielmodi',
      player_perspectives: 'Spielperspektiven',
      themes: 'Themen',
      summary: 'Zusammenfassung',
      country: 'Herkunftsland',
      artist_type: 'Art des Interpreten',
      disambiguation: 'Zusatz zur Unterscheidung',
      release_type: 'Veröffentlichungsart',
      secondary_types: 'Weitere Veröffentlichungsarten',
      label: 'Plattenlabel',
      artist: 'Interpret',
      album_artist: 'Albuminterpret',
      album: 'Album',
      birth_date: 'Geburtsdatum',
      death_date: 'Sterbedatum',
      alternate_names: 'Weitere Namen',
      author_names: 'Autorennamen',
      publishers: 'Verlage',
      language: 'Sprache',
      narrator: 'Sprecher',
      number_of_pages: 'Seitenzahl',
    },
  },
  // Media type specific
  game: {
    edition: 'Spielausgabe',
    romVersion: 'ROM-Version',
    retryRoms: 'ROMs erneut laden',
    romSaveError: 'Die Auswahl konnte nicht gespeichert werden.',
    regions: {
      europe: 'Europa',
      usa: 'USA',
      japan: 'Japan',
      world: 'Weltweit',
      germany: 'Deutschland',
    },
    linkIGDB: 'Verknüpfen',
    noMatch: 'Keine Treffer. Versuche es mit dem Originaltitel.',
    igdbUnavailable: 'IGDB ist nicht erreichbar. Prüfe die Zugangsdaten unter Metadaten.',
    igdbConflict: 'Das Spiel oder die IGDB-ID ist bereits verknüpft oder gesperrt.',
    searchIGDB: 'IGDB durchsuchen',
    searchForGames: 'Nach Spielen suchen',
  },
  show: {
    label: 'Serie',
    firstAired: 'Erste Ausstrahlung',
    lastAired: 'Letzte Ausstrahlung',
    seasons: 'Staffeln',
    season: 'Staffel',
    episodes: 'Episoden',
    episode: 'Episode',
  },
  movie: {
    label: 'Film',
    releaseDate: 'Erscheinungsdatum',
  },
  artist: {
    popular: 'Beliebte Titel',
    mostPlayed: 'Bei dir meistgespielt',
    showAll: 'Alle {count} Titel anzeigen',
    showLess: 'Weniger anzeigen',
    wikipediaExcerpt: 'Auszug aus Wikipedia ({language})',
    discography: 'Diskografie',
    releases: {
      albums: 'Alben',
      eps: 'EPs',
      singles: 'Singles',
      live: 'Live-Aufnahmen',
      soundtracks: 'Soundtracks',
      remixes: 'Remixe',
      mixtapes: 'Mixtapes',
      djMixes: 'DJ-Mixe',
      compilations: 'Compilations',
      demos: 'Demos',
      broadcasts: 'Rundfunksendungen',
      interviews: 'Interviews',
      audiobooks: 'Hörbücher',
      audioDramas: 'Hörspiele',
      spokenWord: 'Spoken Word',
      fieldRecordings: 'Feldaufnahmen',
      other: 'Weitere Veröffentlichungen',
    },
    updated: 'Diskografie aktualisiert.',
    refreshFailed:
      'Diskografie konnte nicht aktualisiert werden. Die bisherigen Alben bleiben erhalten.',
  },
  album: {
    tracks: 'Titel',
  },
  book: {
    label: 'Buch',
  },
  // Movie Page
  moviePage: {
    // Error states
    backToMovies: 'Zurück zu Filme',
    noPosterAvailable: 'Kein Poster verfügbar',

    // Movie status
    released: 'Veröffentlicht',
    upcoming: 'Demnächst',
    unknownStatus: 'Unbekannt',

    // Actions
    play: 'Abspielen',
    addToList: 'Zur Liste hinzufügen',
    autoDownload: 'Automatischer Download',
    searchReleases: 'Releases suchen',
    back: 'Zurück',
    download: 'Herunterladen',
    details: 'Details',

    // Sections
    overview: 'Übersicht',
    availableReleases: 'Verfügbare Releases',
    releasesFound: '{count} Release gefunden | {count} Releases gefunden',
    movieFiles: 'Film-Dateien',
    filesAvailable: '{count} Datei verfügbar | {count} Dateien verfügbar',

    // No releases state
    noReleasesFound: 'Keine Releases gefunden',
    noReleasesHint: 'Suche nach Releases, um Download-Optionen für diesen Film zu finden.',
    searchForReleases: 'Nach Releases suchen',
    loadingReleases: 'Releases werden geladen...',

    // No files state
    noFilesFound: 'Keine Dateien gefunden',
    noFilesHint: 'Für diesen Film sind derzeit keine Dateien verfügbar.',

    // Table columns
    title: 'Titel',
    score: 'Bewertung',
    quality: 'Qualität',
    size: 'Größe',
    source: 'Quelle',
    links: 'Links',
    actions: 'Aktionen',
    unknown: 'Unbekannt',

    // Add to list dialog
    addToListTitle: '"{title}" zur Liste hinzufügen',
    loadingLists: 'Listen werden geladen...',
    noListsAvailable: 'Keine Listen verfügbar',
    createListFirst: 'Erstelle zuerst eine Liste, um Einträge hinzuzufügen.',
    createNewList: 'Neue Liste erstellen',
    selectList: 'Wähle eine Liste aus, zu der du diesen Eintrag hinzufügen möchtest:',
    searchLists: 'Listen durchsuchen...',
    items: 'Einträge',
    noListsMatching: 'Keine Listen gefunden, die "{query}" entsprechen',
    cancel: 'Abbrechen',

    // Tooltips
    playTooltip: 'Film abspielen',
    addToListTooltip: 'Zu einer Liste hinzufügen',
    autoDownloadTooltip: 'Bestes Release automatisch herunterladen',
    searchReleasesTooltip: 'Nach verfügbaren Releases suchen',
    backTooltip: 'Zurück zur Filmübersicht',
    downloadTooltip: 'Dieses Release herunterladen',
    detailsTooltip: 'Release-Details anzeigen',
    playFileTooltip: 'Diese Datei abspielen',
    fileDetailsTooltip: 'Datei-Details anzeigen',

    // Favorites
    addToFavorites: 'Zu Favoriten hinzufügen',
    removeFromFavorites: 'Aus Favoriten entfernen',
    markPlayed: 'Als gesehen markieren',
    markUnplayed: 'Als ungesehen markieren',
    addedToFavorites: 'Zu Favoriten hinzugefügt',
    removedFromFavorites: 'Aus Favoriten entfernt',
    favoriteError: 'Fehler beim Aktualisieren der Favoriten',
    failedToUpdateFavorites: 'Favoriten konnten nicht aktualisiert werden',
    myFavorites: 'Meine Favoriten',
    noFavoritesYet:
      'Noch keine Favoriten. Klicke auf das Herz-Symbol bei Filmen oder Serien, um sie hier hinzuzufügen.',

    // Quality warnings
    lowQualityWarningTitle: 'Warnung: Niedrige Qualität',
    lowQualityFileWarning:
      'Diese Datei ist eine CAM oder Telesync Version mit typischerweise schlechter Video- und Audioqualität. Möchten Sie trotzdem fortfahren?',
    lowQualityReleasesWarning:
      'Für diesen Film sind nur CAM oder Telesync Releases verfügbar. Diese haben typischerweise schlechte Video- und Audioqualität. Möchten Sie trotzdem fortfahren?',
    lowQualityCancel: 'Abbrechen',
    lowQualityProceed: 'Trotzdem abspielen',
  },
  // Media Detail (unified)
  mediaDetail: {
    resume: 'Weitersehen',
    remainingMinutes: 'Noch {count} Min.',
    manageMedia: 'Medien verwalten',
    noEpisodes: 'Keine Folgen verfügbar',
    retryEpisodes: 'Folgen erneut laden',
    seasonDetails: 'Staffeldetails',
    download: 'Auf Gerät speichern',
    removeDownload: 'Download löschen',
    downloading: 'Wird geladen … {percent} %',
    downloadQueued: 'Wird vorbereitet …',
    downloadFailed: 'Download fehlgeschlagen',
    playOffline: 'Offline abspielen',
    hideRecommendation: 'Nicht mehr empfehlen',
    undoRecommendation: 'Wieder empfehlen',
    nextDownload: 'Nächste Folgen im ungetakteten WLAN herunterladen',
    downloadCount: 'Folgen im Voraus',
    downloadSpace: 'Speicherlimit (GB)',
    downloadCleanup: 'Automatisch geladene Folgen nach dem Abspielen löschen',
    emptyDownloads: 'Keine Downloads verfügbar',
    downloadReady: 'Auf diesem Gerät verfügbar',
    notifyWhenAvailable: 'Benachrichtigen wenn verfügbar',
    watching: 'Wird beobachtet',
    searchingReleases: 'Suche nach Releases...',
    filesUpdated: 'Dateien aktualisiert',
    externalLinks: 'Externe Links',
    subtitles: 'Untertitel',
    lyrics: 'Songtexte',
    artwork: 'Artwork',
    language: 'Sprache',
    provider: 'Provider',
    syncedLyrics: 'Synchronisierte Lyrics',
    plainLyrics: 'Plaintext-Lyrics',
    imageType: 'Bildtyp',
    poster: 'Poster',
    backdrop: 'Backdrop',
    uploadArtwork: 'Artwork hochladen',
    gameStreaming: 'Spielprofil',
    runtime: 'Runner oder Launcher',
    sharedRuntimeHint:
      'Alle Spiele mit diesem Profil teilen sich pro Nutzer ein Datenverzeichnis. Für eine Sammlung mit einem Starter wählst du bei jedem Teil dieses Profil.',
    runtimeHint: 'Leer lassen, um den Runner automatisch zu wählen.',
    appRef: 'Startziel',
    appRefHint: 'Die Vorlage verwendet diesen Wert als Startziel, z. B. die Steam-App-ID.',
    dockerImage: 'Docker-Image',
    dockerImageOverrideHint: 'Runner-Image für dieses Spiel überschreiben',
    defaultSteam: 'Steam-Default',
    defaultRuntime: 'Standard',
    defaultSteamImage: 'Leer lassen, um das Steam-Default-Image zu verwenden.',
    streamingSettingsSaved: 'Spielstreaming-Einstellungen gespeichert',
    streamingSettingsSaveFailed: 'Spielstreaming-Einstellungen konnten nicht gespeichert werden',
    invalidDockerImage: 'Ungültige Docker-Image-Referenz',
  },
  // Show Page
  showPage: {
    // Error states
    backToShows: 'Zurück zu Serien',
    noPosterAvailable: 'Kein Poster verfügbar',

    // Show status
    unknown: 'Unbekannt',
    tba: 'Noch nicht bekannt',
    toBeAnnounced: 'Noch nicht bekannt gegeben',
    endedYear: 'Beendet {year}',
    lastAiredYear: 'Zuletzt ausgestrahlt {year}',

    // Actions
    watch: 'Anschauen',
    addToList: 'Zur Liste hinzufügen',
    autoDownload: 'Automatischer Download',
    back: 'Zurück zu Serien',

    // Sections
    overview: 'Übersicht',
    seasons: 'Staffeln',
    showDetails: 'Serien-Details',
    episodes: '{count} Episode | {count} Episoden',
    season: 'Staffel {number}',

    // Details
    firstAirDate: 'Erstausstrahlung',
    lastAirDate: 'Letzte Ausstrahlung',
    originalTitle: 'Originaltitel',
    tmdbId: 'TMDB ID',
    added: 'Hinzugefügt',
    startedBy: 'Gestartet von',
    lastUpdated: 'Zuletzt aktualisiert',
    lastSearchedAt: 'Zuletzt gesucht am',
    lastMetadataUpdate: 'Letztes Metadaten-Update',

    // Notifications
    noSeasonsAvailable: 'Keine Staffeln für diese Serie verfügbar',
    noSeasonsFound: 'Keine Staffeln für diese Serie gefunden',
    noEpisodesAvailable: 'Keine Episoden in der ersten Staffel verfügbar',
    noEpisodesFound: 'Keine Episoden in der ersten Staffel gefunden',
    failedToStartPlayback: 'Wiedergabe der Serie konnte nicht gestartet werden',
    addedToList: '"{title}" wurde zu deiner Liste hinzugefügt',
    addedToFavorites: '"{title}" wurde zu den Favoriten hinzugefügt',
    removedFromFavorites: '"{title}" wurde aus den Favoriten entfernt',
    failedToUpdateFavoriteStatus: 'Favoriten-Status konnte nicht aktualisiert werden',
    autoDownloadInitiated: 'Automatischer Download wurde für "{title}" gestartet',
    failedToInitiateAutoDownload: 'Automatischer Download konnte nicht gestartet werden',
    downloadQueued: 'Download für "{title}" wurde in die Warteschlange gestellt',
    failedToQueueDownload: 'Download konnte nicht gestartet werden',
    startDownload: 'Download starten',
    releaseHasNoLinks: 'Dieses Release hat keine Download-Links',
    noDownloadsFound: 'Keine Downloads gefunden',
    status: 'Status',
    progress: 'Fortschritt',
    metadataRefreshQueued:
      'Metadaten-Aktualisierung für "{title}" wurde in die Warteschlange gestellt',
    failedToRefreshMetadata: 'Metadaten konnten nicht aktualisiert werden',
    noShowIdProvided: 'Keine Serien-ID angegeben',
    failedToLoadShowDetails: 'Serien-Details konnten nicht geladen werden',
  },
  // Episode Page
  episodePage: {
    // Error states
    backToSeason: 'Zurück zur Staffel',
    noImageAvailable: 'Kein Bild verfügbar',

    // Status
    comingSoon: 'Demnächst',
    unknown: 'Unbekannt',

    // Actions
    watchEpisode: 'Episode ansehen',
    autoDownload: 'Automatischer Download',
    searchReleases: 'Releases suchen',
    backToSeasonBtn: 'Zurück zur Staffel',

    // Navigation
    previousEpisode: 'Vorherige Episode',
    nextEpisode: 'Nächste Episode',

    // Sections
    episodeOverview: 'Episoden-Übersicht',
    episodeFiles: 'Episoden-Dateien',
    filesAvailable: '{count} Datei verfügbar | {count} Dateien verfügbar',
    availableReleases: 'Verfügbare Releases',
    releasesFound: '{count} Release gefunden | {count} Releases gefunden',
    lastSearched: 'Zuletzt gesucht: {time}',

    // No files state
    noFilesAvailable: 'Keine Dateien für diese Episode verfügbar',
    noFilesAvailableShort: 'Keine Dateien verfügbar',
    loadingFiles: 'Dateien werden geladen...',

    // No releases state
    noReleasesFound: 'Keine Releases gefunden',
    noReleasesHint: 'Suche nach Releases, um Download-Optionen für diese Episode zu finden.',
    searchForReleases: 'Nach Releases suchen',
    loadingReleases: 'Releases werden geladen...',

    // Real-time updates
    releasesUpdated: 'Releases aktualisiert',
    filesUpdated: 'Dateien aktualisiert',

    // Table columns
    resolution: 'Auflösung',
    codec: 'Codec',
    size: 'Größe',
    duration: 'Dauer',
    actions: 'Aktionen',
    quality: 'Qualität',
    source: 'Quelle',
    score: 'Bewertung',
    indexer: 'Indexer',

    // Tooltips
    probeFile: 'Datei prüfen (Metadaten aktualisieren)',
    deleteFile: 'Datei löschen',
    downloadRelease: 'Dieses Release herunterladen',

    // Delete dialog
    deleteFileTitle: 'Datei löschen',
    deleteFileMessage: 'Möchten Sie diese Datei wirklich löschen?',
    deleteFromDisk: 'Auch physische Datei von der Festplatte löschen',
    cancel: 'Abbrechen',
    delete: 'Löschen',
  },
  seasonPage: {
    // Error states
    backToShow: 'Zurück zur Serie',
    noPosterAvailable: 'Kein Poster verfügbar',

    // Season title
    seasonTitle: 'Staffel {number}',

    // Chips
    episodes: '{count} Episode | {count} Episoden',

    // Actions
    watchSeason: 'Staffel ansehen',
    downloadSeason: 'Staffel herunterladen',
    backToShowBtn: 'Zurück zur Serie',

    // Navigation
    previousSeason: 'Vorherige Staffel',
    nextSeason: 'Nächste Staffel',

    // Sections
    seasonOverview: 'Staffel-Übersicht',
    episodesSection: 'Episoden',
    seasonInformation: 'Staffel-Informationen',

    // Episode card
    comingSoon: 'Demnächst',
    releasesIn: 'Erscheint {time}',
    noDescription: 'Keine Beschreibung für diese Episode verfügbar.',
    play: 'Abspielen',
    episodeDetails: 'Episoden-Details',

    // Sidebar info
    firstAired: 'Erstausstrahlung',
    episodesCount: 'Episoden',
    status: 'Status',
    available: 'Verfügbar',

    // Relative dates
    tomorrow: 'morgen',
    inDays: 'in {count} Tag | in {count} Tagen',
    inWeeks: 'in {count} Woche | in {count} Wochen',
    inMonths: 'in {count} Monat | in {count} Monaten',
    inYears: 'in {count} Jahr | in {count} Jahren',
  },
  // Favorites page
  favorites: {
    title: 'Meine Favoriten',
    monitoredTooltip: 'Überwacht — automatischer Download & Upgrades',
    drawerTitle: 'Favoriten',
    filterAll: 'Alle',
    empty:
      'Noch keine Favoriten. Klicke auf das Herz-Symbol bei einem Inhalt, um ihn hier hinzuzufügen.',
    loadError: 'Favoriten konnten nicht geladen werden',
  },
  trailersPage: {
    watch: 'Trailer ansehen',
    preparing: 'Trailer wird vorbereitet …',
    unavailable: 'Dieser Trailer ist aktuell nicht verfügbar.',
    title: 'Trailer',
    mediaType: 'Medientyp',
    search: 'Trailer suchen',
    empty: 'Keine Trailer gefunden',
    trailerCount: '{count} Trailer | {count} Trailer',
  },
  // Movies page
  moviesPage: {
    // Hero carousel
    trendingNow: 'Trending Jetzt',
    watchNow: 'Jetzt ansehen',
    noTrendingMovies: 'Keine Trending-Filme verfügbar',
    // Sections
    continueWatching: 'Fortsetzen',
    favorites: 'Meine Favoriten',
    noFavorites:
      'Noch keine Lieblingsfilme. Klicke auf das Herz-Symbol bei einem Film, um ihn hier hinzuzufügen.',
    trending: 'Trending',
    seeAll: 'Alle anzeigen',
    // Placeholders
    continueWatchingPlaceholder: 'Platzhalter für Fortsetzen',
    noMoviesInGenre: 'Keine Filme verfügbar in {genre}',
    // Search
    searchMovies: 'Filme suchen',
    searchPlaceholder: 'Nach Filmen suchen...',
    search: 'Suchen',
    cancel: 'Abbrechen',
    // Notifications
    viewingTrendingList: 'Vollständige Trending-Filme-Liste anzeigen',
    viewingGenreMovies: 'Alle Filme im Genre {genre} anzeigen',
    searchingFor: 'Suche nach: {query}',
    // Loading and errors
    failedToLoadGenres: 'Fehler beim Laden der Genres',
    // Misc
    tba: 'TBA',
    moreInfo: 'Mehr Infos',
  },
  // Shows page
  showsPage: {
    // Hero carousel
    trendingNow: 'Trending Jetzt',
    watchNow: 'Jetzt ansehen',
    noTrendingShows: 'Keine Trending-Serien verfügbar',
    // Sections
    continueWatching: 'Fortsetzen',
    trending: 'Trending',
    seeAll: 'Alle anzeigen',
    // Placeholders
    continueWatchingPlaceholder: 'Platzhalter für Fortsetzen',
    noShowsInGenre: 'Keine Serien verfügbar in {genre}',
    noFavoriteShows:
      'Noch keine Lieblingsserien. Klicke auf das Herz-Symbol bei Serien, um sie hier hinzuzufügen.',
    // Search
    searchShows: 'Serien suchen',
    searchPlaceholder: 'Nach Serien suchen...',
    search: 'Suchen',
    cancel: 'Abbrechen',
    // Notifications
    viewingTrendingList: 'Vollständige Trending-Serien-Liste anzeigen',
    viewingGenreShows: 'Alle Serien im Genre {genre} anzeigen',
    searchingFor: 'Suche nach: {query}',
    // Loading and errors
    failedToLoadGenres: 'Fehler beim Laden der Genres',
    // Misc
    tba: 'TBA',
    moreInfo: 'Mehr Infos',
  },
  // Games page
  gamesPage: {
    trendingNow: 'Trending Jetzt',
    play: 'Spielen',
    moreInfo: 'Mehr Infos',
    noTrending: 'Keine Trending-Spiele verfügbar',
    noFavorites:
      'Noch keine Lieblingsspiele. Klicke auf das Herz-Symbol bei einem Spiel, um es hier hinzuzufügen.',
    seeAll: 'Alle anzeigen',
    noItemsInGenre: 'Keine Spiele verfügbar in {genre}',
    failedToLoadGenres: 'Fehler beim Laden der Genres',
    viewingGenre: 'Alle Spiele im Genre {genre} anzeigen',
  },
  // Music page
  musicPage: {
    trendingNow: 'Trending Jetzt',
    play: 'Abspielen',
    moreInfo: 'Mehr Infos',
    noTrending: 'Keine Trending-Musik verfügbar',
    noFavorites:
      'Noch keine Lieblingsmusik. Klicke auf das Herz-Symbol bei Musik, um sie hier hinzuzufügen.',
    seeAll: 'Alle anzeigen',
    noItemsInGenre: 'Keine Musik verfügbar in {genre}',
    failedToLoadGenres: 'Fehler beim Laden der Genres',
    viewingGenre: 'Alle Musik im Genre {genre} anzeigen',
  },
  // Books page
  booksPage: {
    trendingNow: 'Trending Jetzt',
    play: 'Lesen',
    moreInfo: 'Mehr Infos',
    noTrending: 'Keine Trending-Bücher verfügbar',
    noFavorites:
      'Noch keine Lieblingsbücher. Klicke auf das Herz-Symbol bei einem Buch, um es hier hinzuzufügen.',
    seeAll: 'Alle anzeigen',
    noItemsInGenre: 'Keine Bücher verfügbar in {genre}',
    failedToLoadGenres: 'Fehler beim Laden der Genres',
    viewingGenre: 'Alle Bücher im Genre {genre} anzeigen',
  },
  // Index page
  indexPage: {
    trendingNow: 'Trending Jetzt',
    watchNow: 'Jetzt ansehen',
    moreInfo: 'Mehr Infos',
    continueWatching: 'Fortsetzen',
    trending: 'Trending',
    seeAll: 'Alle anzeigen',
    searchContent: 'Inhalte suchen',
    cancel: 'Abbrechen',
    search: 'Suchen',
    searchPlaceholder: 'Nach Filmen, Serien, Spielen suchen...',
    clearSearch: 'Suchtext löschen',
    closeSearch: 'Suche schließen',
    noTrendingContent: 'Keine Trending-Inhalte verfügbar',
    continueWatchingPlaceholder: 'Keine Inhalte zum Fortsetzen verfügbar',
    noContentInGenre: 'Keine Inhalte in diesem Genre verfügbar',
    viewingTrendingList: 'Trending-Inhalte anzeigen',
    viewingGenreContent: 'Inhalte nach Genre anzeigen',
    searchingFor: 'Suche nach: {query}',
    failedToLoadGenres: 'Fehler beim Laden der Genres',
  },
  // Person / filmography page
  person: {
    movies: 'Filme',
    shows: 'Serien',
    info: 'Info',
    biography: 'Biografie',
    loadFailed: 'Diese Person konnte nicht geladen werden.',
    creditsFailed: 'Die Filmografie konnte nicht geladen werden.',
    importFailed: 'Die Filmografie konnte nicht aktualisiert werden.',
    departments: {
      Acting: 'Schauspiel',
      Directing: 'Regie',
      Writing: 'Drehbuch',
      Production: 'Produktion',
      Camera: 'Kamera',
      Editing: 'Schnitt',
      Sound: 'Ton',
      Art: 'Szenenbild',
      'Costume & Make-Up': 'Kostüm und Maske',
      'Visual Effects': 'Visuelle Effekte',
      Lighting: 'Beleuchtung',
      Creator: 'Konzept',
    },
    noCredits: 'Noch keine Filmografie verfügbar.',
    loadingCredits: 'Filmografie wird geladen...',
    refreshFilmography: 'Aktualisieren',
    importingFilmography: 'Filmografie wird importiert...',
  },
  recs: {
    for_you: 'Für dich',
    top_picks: 'Top-Auswahl für dich',
    because_you_watched: 'Weil du {title} geschaut hast',
    friends_watching: 'Freunde schauen gerade',
    friends_watched_by: '{names} haben geschaut',
    friends_and_n_more: '{name} und {count} weitere',
    similar_to: 'Ähnlich zu {title}',
    movie_collection: 'Filmreihe',
    trending_for_you: 'Trending für dich',
  },
  // List Page
  listPage: {
    backToLists: 'Zurück zu Listen',
    list: 'Liste',
    playlist: 'Wiedergabeliste',
    view: 'Ansicht',
    gridView: 'Posteransicht',
    listView: 'Listenansicht',
    episode: 'Folge',
    audiobook: 'Hörbuch',
    editList: 'Liste bearbeiten',
    deleteList: 'Liste löschen',
    like: 'Gefällt mir',
    playPlaylist: 'Playlist abspielen',
    playlistEmpty: 'Playlist ist leer',
    failedToPlayPlaylist: 'Playlist konnte nicht abgespielt werden',
    noItems: 'Keine Elemente in dieser Liste',
    noItemsDesc: 'Öffne einen Titel und wähle „{action}“.',
    removeFromList: 'Aus Liste entfernen',
    public: 'Öffentlich',
    private: 'Privat',
    unlisted: 'Nicht gelistet',
    userList: 'Benutzerliste',
    systemList: 'Systemliste',
    byUser: 'von {name}',
    movie: 'Film',
    tvShow: 'Serie',
    game: 'Spiel',
    unknown: 'Unbekannt',
    unknownItem: 'Unbekanntes Element',
    noListIdProvided: 'Keine Listen-ID angegeben',
    failedToLoadList: 'Listendetails konnten nicht geladen werden',
    failedToLoadItems: 'Listenelemente konnten nicht geladen werden',
    editListTitle: 'Liste bearbeiten',
    listName: 'Name',
    listNameRequired: 'Name ist erforderlich',
    listDescription: 'Beschreibung',
    listVisibility: 'Sichtbarkeit',
    listTags: 'Tags',
    listTagsHint: 'Kommagetrennte Tags',
    translations: 'Übersetzungen',
    save: 'Speichern',
    listUpdated: 'Liste erfolgreich aktualisiert',
    failedToUpdateList: 'Liste konnte nicht aktualisiert werden',
    listLiked: 'Liste gefällt mir!',
    failedToLikeList: 'Gefällt mir konnte nicht gesetzt werden',
    itemRemoved: 'Element aus Liste entfernt',
    failedToRemoveItem: 'Element konnte nicht entfernt werden',
    deleteListTitle: 'Liste löschen',
    deleteListConfirm:
      'Möchtest du "{name}" wirklich löschen? Diese Aktion kann nicht rückgängig gemacht werden.',
    deleteBtn: 'Löschen',
    listDeleted: 'Liste "{name}" erfolgreich gelöscht',
    failedToDeleteList: 'Liste konnte nicht gelöscht werden',
  },
}
