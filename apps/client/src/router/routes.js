const routes = [
  {
    path: '/controller',
    name: 'couch-controller',
    component: () => import('src/features/gaming/couch-play/CouchControllerPage.vue'),
    meta: { requiresAuth: false },
  },
  // Installation route (no auth required, only available before first user)
  {
    path: '/install',
    component: () => import('layouts/EmptyLayout.vue'),
    meta: { requiresAuth: false },
    children: [
      {
        path: '',
        component: () => import('src/features/setup/InstallPage.vue'),
        meta: { requiresAuth: false },
      },
    ],
  },
  // Authentication routes (no auth required)
  {
    path: '/auth',
    component: () => import('layouts/EmptyLayout.vue'),
    meta: { requiresAuth: false },
    children: [
      {
        path: 'login',
        component: () => import('src/features/auth/LoginPage.vue'),
        meta: { requiresAuth: false },
      },
      {
        path: 'callback',
        component: () => import('src/features/auth/CallbackPage.vue'),
        meta: { requiresAuth: false },
      },
      {
        path: 'register/:token',
        component: () => import('src/features/auth/RegisterPage.vue'),
        meta: { requiresAuth: false },
      },
      {
        path: 'forgot-password',
        component: () => import('src/features/auth/ForgotPasswordPage.vue'),
        meta: { requiresAuth: false },
      },
      {
        path: 'verify-email',
        component: () => import('src/features/auth/VerifyEmailPage.vue'),
        meta: { requiresAuth: false },
      },
      {
        path: 'reset-password',
        component: () => import('src/features/auth/ResetPasswordPage.vue'),
        meta: { requiresAuth: false },
      },
    ],
  },
  // Public registration route with invite token as query parameter
  {
    path: '/register',
    component: () => import('layouts/EmptyLayout.vue'),
    meta: { requiresAuth: false },
    children: [
      {
        path: '',
        component: () => import('src/features/auth/RegisterPage.vue'),
        meta: { requiresAuth: false },
      },
    ],
  },

  {
    path: '/couch/play',
    name: 'couch-play',
    component: () => import('src/features/gaming/couch-play/CouchPlayPage.vue'),
    meta: { requiresAuth: true, pageTitle: 'party.couch.title' },
  },

  // Main application routes (auth required)
  {
    path: '/',
    component: () => import('layouts/MainLayout.vue'),
    meta: { requiresAuth: true },
    children: [
      {
        path: '',
        component: () => import('src/features/library/MediaListPage.vue'),
        meta: { requiresAuth: true, isHome: true, pageTitle: 'home', contentHeading: true },
      },
      {
        path: '/favorites',
        component: () => import('src/features/library/FavoritesPage.vue'),
        meta: { requiresAuth: true, pageTitle: 'favorites.title' },
      },
      {
        path: '/history',
        component: () => import('src/features/account/history/ViewingHistoryPage.vue'),
        meta: { requiresAuth: true, pageTitle: 'viewingHistory.title' },
      },
      {
        path: '/membership',
        component: () => import('src/features/account/membership/MembershipPage.vue'),
        meta: { requiresAuth: true, pageTitle: 'membership.title' },
      },
      {
        path: '/friends',
        component: () => import('src/features/account/social/FriendsPage.vue'),
        meta: { requiresAuth: true, pageTitle: 'friends.title' },
      },
      {
        path: '/invite-a-friend',
        component: () => import('src/features/account/social/InviteFriendsPage.vue'),
        meta: { requiresAuth: true, pageTitle: 'invite.title' },
      },
      {
        path: '/play/:id',
        name: 'play',
        component: () => import('src/features/playback/PlayPage.vue'),
        meta: { requiresAuth: true, pageTitle: 'settings.playback' },
      },

      {
        path: '/requests',
        component: () => import('src/features/acquisition/AcquisitionPage.vue'),
        props: { view: 'requests', personal: true },
        meta: { requiresAuth: true, pageTitle: 'acquisition.myRequests' },
      },
      {
        path: '/issues',
        component: () => import('src/features/acquisition/AcquisitionPage.vue'),
        props: { view: 'issues', personal: true },
        meta: { requiresAuth: true, pageTitle: 'acquisition.myIssues' },
      },
      // Central media detail page — /media/:guid
      {
        path: '/media/:guid',
        name: 'media-detail',
        component: () => import('src/features/library/details/MediaDetailPage.vue'),
        meta: { requiresAuth: true, pageTitle: 'moviePage.details', contentHeading: true },
      },
      // Library browse pages — /movies, /shows, /games, /music, /books
      {
        path: '/:mediaType(movies|shows|games|music|books)',
        component: () => import('src/features/library/MediaListPage.vue'),
        meta: { requiresAuth: true, contentHeading: true },
      },
      {
        path: '/lists/:guid',
        component: () => import('src/features/library/lists/ListPage.vue'),
        meta: { requiresAuth: true, pageTitle: 'listPage.list', contentHeading: true },
      },
      {
        path: '/playlists/:guid',
        component: () => import('src/features/library/lists/ListPage.vue'),
        meta: { requiresAuth: true, pageTitle: 'listPage.playlist', contentHeading: true },
      },
      {
        path: '/settings',
        component: () => import('src/features/account/UserSettingsPage.vue'),
        meta: { requiresAuth: true, pageTitle: 'settings.title' },
      },
      {
        path: '/search',
        component: () => import('src/features/search/SearchResultsPage.vue'),
        meta: { requiresAuth: true, pageTitle: 'mobileNav.search', contentHeading: true },
      },
      {
        path: '/person/:guid',
        name: 'person',
        component: () => import('src/features/library/people/PersonPage.vue'),
        meta: { requiresAuth: true, pageTitle: 'searchResultsPage.people', contentHeading: true },
      },
    ],
  },

  // Keep the guided setup outside the admin shell, with the same access checks.
  {
    path: '/admin/setup',
    component: () => import('layouts/EmptyLayout.vue'),
    meta: { requiresAuth: true, requiresAdmin: true },
    children: [{ path: '', component: () => import('src/features/setup/SetupPage.vue') }],
  },
  // Admin routes
  {
    path: '/admin',
    component: () => import('layouts/AdminLayout.vue'),
    meta: { requiresAuth: true, requiresAdmin: true },
    children: [
      {
        path: '',
        component: () => import('src/features/admin/dashboard/DashboardPage.vue'),
      },
      {
        path: 'active-sessions',
        component: () => import('src/features/admin/sessions/SessionsPage.vue'),
      },
      {
        path: 'requests',
        component: () => import('src/features/acquisition/AcquisitionPage.vue'),
        props: { view: 'requests' },
      },
      {
        path: 'issues',
        component: () => import('src/features/acquisition/AcquisitionPage.vue'),
        props: { view: 'issues' },
      },
      {
        path: 'missing',
        component: () => import('src/features/acquisition/AcquisitionPage.vue'),
        props: { view: 'missing' },
      },
      {
        path: 'replaced',
        component: () => import('src/features/acquisition/AcquisitionPage.vue'),
        props: { view: 'replaced' },
      },
      {
        path: 'downloads',
        component: () => import('src/features/admin/acquisition/DownloadsPage.vue'),
      },
      {
        path: 'downloaders',
        component: () => import('src/features/admin/acquisition/downloaders/DownloadersPage.vue'),
      },
      {
        path: 'metadata',
        component: () => import('src/features/admin/libraries/MetadataPage.vue'),
      },
      {
        path: 'libraries/:id',
        component: () => import('src/features/admin/libraries/LibrarySettingsPage.vue'),
        props: (route) => ({ libraryId: route.params.id }),
      },
      {
        path: 'logs',
        component: () => import('src/features/admin/system/LogsPage.vue'),
      },
      {
        path: 'monitor',
        component: () => import('src/features/admin/system/SystemMonitorPage.vue'),
      },
      {
        path: 'tasks/scan/:runId([a-zA-Z0-9_-]+)',
        meta: { pageTitle: 'setupGuide.scanTitle' },
        component: () => import('src/features/setup/SetupScan.vue'),
        props: true,
      },
      {
        path: 'tasks',
        component: () => import('src/features/admin/system/TasksPage.vue'),
      },
      {
        path: 'users',
        component: () => import('src/features/admin/access/UsersPage.vue'),
      },
      {
        path: 'users/create',
        meta: { pageTitle: 'adminUsers.addUser' },
        component: () => import('src/features/admin/users/EditUserPage.vue'),
      },
      {
        path: 'users/:guid',
        meta: { pageTitle: 'adminUserPage.title' },
        component: () => import('src/features/admin/users/UserPage.vue'),
      },
      {
        path: 'users/:guid/edit',
        meta: { pageTitle: 'editUser.title' },
        component: () => import('src/features/admin/users/EditUserPage.vue'),
      },
      {
        path: 'groups',
        component: () => import('src/features/admin/access/GroupsPage.vue'),
      },
      {
        path: 'groups/create',
        meta: { pageTitle: 'adminGroups.createGroup' },
        component: () => import('src/features/admin/access/EditGroupPage.vue'),
      },
      {
        path: 'groups/:id/edit',
        meta: { pageTitle: 'adminGroups.editGroup' },
        component: () => import('src/features/admin/access/EditGroupPage.vue'),
      },
      {
        path: 'devices',
        component: () => import('src/features/admin/devices/DevicesPage.vue'),
      },
      {
        path: 'banners',
        component: () => import('src/features/admin/content/BannersPage.vue'),
      },
      {
        path: 'banners/create',
        meta: { pageTitle: 'adminBanners.createBanner' },
        component: () => import('src/features/admin/content/BannerFormPage.vue'),
      },
      {
        path: 'banners/:guid/edit',
        meta: { pageTitle: 'adminBanners.editBanner' },
        component: () => import('src/features/admin/content/BannerFormPage.vue'),
      },
      {
        path: 'invites',
        component: () => import('src/features/admin/access/InvitesPage.vue'),
      },
      {
        path: 'lists',
        component: () => import('src/features/admin/collections/ListsPage.vue'),
      },
      {
        path: 'page-layouts',
        component: () => import('src/features/admin/content/PageLayoutsPage.vue'),
      },
      {
        path: 'page-layouts/create',
        meta: { pageTitle: 'pageLayouts.create' },
        component: () => import('src/features/admin/content/EditPageLayoutPage.vue'),
      },
      {
        path: 'page-layouts/:guid',
        meta: { pageTitle: 'pageLayouts.edit' },
        component: () => import('src/features/admin/content/EditPageLayoutPage.vue'),
      },
      {
        path: 'indexers',
        component: () => import('src/features/admin/acquisition/indexers/IndexersPage.vue'),
      },
      {
        path: 'indexers/create',
        meta: { pageTitle: 'createIndexer.title' },
        component: () => import('src/features/admin/acquisition/indexers/IndexerFormPage.vue'),
      },
      {
        path: 'indexers/:guid/edit',
        meta: { pageTitle: 'editIndexer.title' },
        component: () => import('src/features/admin/acquisition/indexers/IndexerFormPage.vue'),
      },
      {
        path: 'link',
        component: () => import('src/features/admin/link/CloudPage.vue'),
      },
      {
        path: 'settings',
        component: () => import('src/features/admin/configuration/SettingsPage.vue'),
      },
      {
        path: 'parties',
        component: () => import('src/features/admin/sessions/PartiesPage.vue'),
      },
      {
        path: 'packages',
        component: () => import('src/features/admin/billing/PackagesPage.vue'),
      },
      {
        path: 'packages/create',
        meta: { pageTitle: 'adminPackages.createPackage' },
        component: () => import('src/features/admin/billing/EditPackagePage.vue'),
      },
      {
        path: 'packages/:guid/edit',
        meta: { pageTitle: 'adminPackages.editPackage' },
        component: () => import('src/features/admin/billing/EditPackagePage.vue'),
      },
      {
        path: 'vouchers',
        component: () => import('src/features/admin/billing/VouchersPage.vue'),
      },
      {
        path: 'smart-collections',
        component: () => import('src/features/admin/collections/SmartCollectionsPage.vue'),
      },
      {
        path: 'overlays',
        component: () => import('src/features/admin/overlays/OverlayTemplatesPage.vue'),
      },
      {
        path: 'mass-operations',
        component: () => import('src/features/admin/collections/MassOperationsPage.vue'),
      },
      {
        path: 'coordinator',
        name: 'admin-coordinator',
        component: () => import('src/features/admin/coordinator/CoordinatorPage.vue'),
      },
      {
        path: 'game-profiles',
        name: 'admin-game-profiles',
        component: () => import('src/features/admin/game-runtimes/GameRuntimesPage.vue'),
      },
    ],
  },

  // Always leave this as last one,
  // but you can also remove it
  {
    path: '/:catchAll(.*)*',
    component: () => import('src/shared/navigation/ErrorNotFound.vue'),
    meta: { requiresAuth: true },
  },
]

export default routes
