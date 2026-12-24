export default {
  // Navigation
  games: 'Games',
  books: 'Books',
  movies: 'Movies',
  shows: 'Shows',
  music: 'Music',
  users: 'Users',
  downloads: 'Downloads',
  administration: 'Administration',
  home: 'Home',
  // Drawer/Navigation
  mobileNav: {
    label: 'Main navigation',
    home: 'Home',
    search: 'Search',
    library: 'Library',
  },
  drawer: {
    menu: 'Menu',
    myLists: 'My Lists',
    loadingLists: 'Loading lists...',
    noLists: 'No lists available',
    createFirstList: 'Create your first list',
    createNewList: 'Create new list',
    filterAll: 'All',
    libraries: 'Libraries',
    entries: 'entries',
    searchPlaceholder: 'Search...',
    searchImplementing: 'Search is being implemented...',
  },
  // User Menu
  userMenu: {
    settings: 'Settings',
    membership: 'Membership',
    administration: 'Administration',
    logout: 'Logout',
    login: 'Login',
    user: 'User',
    logoutConfirmTitle: 'Logout',
    logoutConfirmMessage: 'Are you sure you want to logout?',
  },
  // Couch / big-picture mode (desktop app)
  couch: {
    open: 'Open',
    back: 'Back',
    space: 'Space',
    erase: 'Delete character',
    title: 'Couch Mode',
    enter: 'Enter couch mode',
    exit: 'Leave couch mode',
    active: 'Couch mode is on',
    // Screen-reader text: the mode is invisible to a sighted user, so it has to
    // be announced rather than only shown.
    status:
      'Couch mode active. Use the arrow keys or a controller to navigate, Enter to open, Escape to leave.',
    noController: 'No controller found — the arrow keys work as well.',
    controller: 'Controller: {name}',
    controllers: '{count} controllers connected',
    // Shown when the shell cannot provide the feature at all (browser build).
    unavailable: 'Couch mode is only available in the desktop app.',
    loading: 'Measuring the layout…',
  },
  desktopUpdates: {
    required:
      'This server needs a newer app. A compatible update is not yet available on this channel.',
    disconnected: 'Connect to your Streamarr server to check for updates.',
    minimum: 'Minimum required · {minimum}',
    recommended: 'Recommended by the server · {recommended}',
    serverPolicy: 'Your server has no valid version policy. Check that the server is up to date.',
    installed: 'Installed version {version}',
    channel: 'Update channel',
    stable:
      'Receive stable versions only. Switching from Beta keeps your current version until a newer stable release is available.',
    beta: 'Receive preview releases as well. They may still have bugs.',
    automatic: 'Automatically check for and download updates',
    approval:
      'Downloads are limited to compatible versions up to the server recommendation. Streamarr asks before installing and restarting.',
    check: 'Check now',
    idle: 'No check yet',
    checking: 'Checking for updates…',
    downloading: 'Downloading update… {percent}%',
    current: 'No newer update is available on this channel for your server.',
    ready: 'Version {version} is ready',
    installing: 'Installing update…',
    review: 'Review update',
    confirm:
      'Streamarr downloaded the update and verified its signature. Install it and restart Streamarr now?',
    install: 'Install and restart',
    later: 'Later',
    busy: 'Updates will wait until playback or your game ends.',
    unsupported: 'Automatic updates are unavailable for this installation.',
    rateLimit: 'GitHub has reached its request limit. Try again later.',
    verification: 'The update failed its signature check. Installation was blocked.',
    invalidRelease:
      'The update does not match your installation. Your current version is unchanged.',
    error: 'The update service is unavailable. You can keep using your installed version.',
    installFailed: 'Installation did not finish. Check system permissions and free disk space.',
  },
  // Desktop app: send a diagnostic report (shell command `report_problem`)
  desktopReport: {
    title: 'Report a problem',
    subtitle: 'Sends diagnostic information to your server log.',
    appVersion: 'App version',
    platform: 'Platform',
    notInstalled: 'not installed',
    notInBuild: 'not in this build',
    logs: 'Player logs',
    logCount: '{count} file(s), {kb} KB',
    noLogs: 'none',
    excluded:
      'No tokens, no server address, no file paths and no machine identifiers are included.',
    collected: 'Collected report',
    send: 'Send report',
  },
}
