export default {
  // Navigation
  games: 'Spiele',
  books: 'Bücher',
  movies: 'Filme',
  shows: 'Serien',
  music: 'Musik',
  users: 'Benutzer',
  downloads: 'Downloads',
  administration: 'Administration',
  home: 'Startseite',
  // Drawer/Navigation
  mobileNav: {
    label: 'Hauptnavigation',
    home: 'Start',
    search: 'Suche',
    library: 'Bibliothek',
  },
  drawer: {
    menu: 'Menü',
    myLists: 'Meine Listen',
    loadingLists: 'Listen werden geladen...',
    noLists: 'Keine Listen vorhanden',
    createFirstList: 'Erstelle deine erste Liste',
    createNewList: 'Neue Liste erstellen',
    filterAll: 'Alle',
    libraries: 'Bibliotheken',
    entries: 'Einträge',
    searchPlaceholder: 'Suchen...',
    searchImplementing: 'Suche wird implementiert...',
  },
  // User Menu
  userMenu: {
    settings: 'Einstellungen',
    membership: 'Mitgliedschaft',
    administration: 'Administration',
    logout: 'Abmelden',
    login: 'Anmelden',
    user: 'Benutzer',
    logoutConfirmTitle: 'Abmelden',
    logoutConfirmMessage: 'Möchten Sie sich wirklich abmelden?',
  },
  // Couch-/Big-Picture-Modus (Desktop-App)
  couch: {
    back: 'Zurück',
    space: 'Leerzeichen',
    erase: 'Zeichen löschen',
    enter: 'Couch-Modus aktivieren',
    exit: 'Normale Größe wiederherstellen',
    status: 'Couch-Modus aktiv. Die Oberfläche wird größer dargestellt.',
  },
  desktopUpdates: {
    required:
      'Dieser Server benötigt eine neuere App. Für den gewählten Kanal ist noch kein passendes Update verfügbar.',
    disconnected: 'Verbinde dich zum Prüfen mit deinem Streamarr-Server.',
    minimum: 'Mindestens erforderlich · {minimum}',
    recommended: 'Empfohlen vom Server · {recommended}',
    serverPolicy: 'Der Server meldet keine gültigen Versionsvorgaben. Prüfe, ob er aktuell ist.',
    installed: 'Installiert ist Version {version}',
    channel: 'Update-Kanal',
    stable:
      'Du erhältst ausschließlich stabile Versionen. Beim Wechsel von Beta zu Stable bleibt deine Version installiert, bis eine neuere stabile Ausgabe erscheint.',
    beta: 'Du erhältst auch Vorabversionen. Sie können noch Fehler enthalten.',
    automatic: 'Updates automatisch prüfen und laden',
    approval:
      'Dein Server gibt vor, bis zu welcher Version du aktualisieren kannst. Du entscheidest, wann Streamarr das Update installiert und neu startet.',
    check: 'Jetzt prüfen',
    idle: 'Noch nicht geprüft',
    checking: 'Suche nach Updates …',
    downloading: 'Update wird geladen … {percent} %',
    current: 'Für diesen Server ist im gewählten Kanal kein neueres Update verfügbar.',
    ready: 'Version {version} ist bereit',
    installing: 'Update wird installiert …',
    review: 'Update ansehen',
    confirm:
      'Das Update ist heruntergeladen und die Signatur geprüft. Möchtest du es jetzt installieren und Streamarr neu starten?',
    install: 'Installieren und neu starten',
    later: 'Später',
    busy: 'Updates warten, bis die Wiedergabe oder das Spiel beendet ist.',
    unsupported: 'Für diese Installation sind keine automatischen Updates verfügbar.',
    rateLimit: 'GitHub lässt gerade keine weiteren Anfragen zu. Versuche es später erneut.',
    verification: 'Die Signatur passt nicht zum Update. Die Installation wurde blockiert.',
    invalidRelease:
      'Das Update passt nicht zu dieser Installation. Die aktuelle Version bleibt erhalten.',
    error:
      'Der Update-Dienst ist gerade nicht erreichbar. Deine installierte Version bleibt verfügbar.',
    installFailed:
      'Installation nicht abgeschlossen. Prüfe die Systemfreigabe und den freien Speicherplatz.',
  },
  // Desktop-App: Diagnosebericht senden (Shell-Command `report_problem`)
  desktopReport: {
    title: 'Problem melden',
    subtitle: 'Sendet Diagnoseinformationen an das Server-Protokoll.',
    appVersion: 'App-Version',
    platform: 'Plattform',
    notInstalled: 'nicht installiert',
    notInBuild: 'nicht in diesem Build',
    logs: 'Spieler-Protokolle',
    logCount: '{count} Datei(en), {kb} KB',
    noLogs: 'keine',
    excluded:
      'Es werden keine Token, keine Serveradresse, keine Dateipfade und keine Gerätekennungen übertragen.',
    collected: 'Gesammelter Bericht',
    send: 'Bericht senden',
  },
}
