import { defineRouter } from '#q-app/wrappers'
import {
  createRouter,
  createMemoryHistory,
  createWebHistory,
  createWebHashHistory,
} from 'vue-router'
import routes from './routes'
import { takeBrowserController } from 'src/features/gaming/couch-play/couchController'
import { needsServerAddress } from 'src/platform/authStorage'
import { synchronizeDesktopConnection } from 'src/platform/desktop/desktopConnection'
import { offlineItems, offlineItem } from 'src/features/downloads/offlineLibrary'
import { useAuthStore } from 'src/shared/session/auth'
import { getInstallStatus } from 'src/features/auth/authService'
import { logger } from 'src/shared/utils/logger'
import { MOBILE_SCROLL_TARGET } from 'src/shared/navigation/mobileNav'
import { preparePageLayout } from 'src/features/library/home/homeSections'

/*
 * If not building with SSR mode, you can
 * directly export the Router instantiation;
 *
 * The function below can be async too; either use
 * async/await or return a Promise which resolves
 * with the Router instance.
 */

export default defineRouter(function (/* { store, ssrContext } */) {
  takeBrowserController()
  const createHistory = process.env.SERVER
    ? createMemoryHistory
    : process.env.VUE_ROUTER_MODE === 'history'
      ? createWebHistory
      : createWebHashHistory

  const Router = createRouter({
    scrollBehavior(to, from, saved) {
      if (to.path === '/search' && saved) return saved
      document.querySelector(MOBILE_SCROLL_TARGET)?.scrollTo(0, 0)
      return { left: 0, top: 0 }
    },
    routes,

    // Leave this as is and make changes in quasar.conf.js instead!
    // quasar.conf.js -> build -> vueRouterMode
    // quasar.conf.js -> build -> publicPath
    history: createHistory(process.env.VUE_ROUTER_BASE),
  })

  // Cache a confirmed installation for this router only. A fresh server
  // needs another check after setup, and a temporary outage must be retried.
  let installed = false
  async function ensureInstalled() {
    if (installed || needsServerAddress()) return true
    try {
      const data = await getInstallStatus()
      installed = data?.installed === true
      return data.installed
    } catch (error) {
      logger.error('Install status check failed:', error?.response?.status)
      return null
    }
  }

  Router.beforeEach(async (to, from, next) => {
    if (to.name === 'couch-controller') return next()
    try {
      const authStore = useAuthStore()

      // Never mount the signed-in shell for a disconnected cold start.
      // Only home and a player for a file owned by this account are available.
      function localNavigation() {
        if (to.path === '/' || (to.name === 'play' && offlineItem(to.params.id))) {
          to.meta.localOnly = true
          return next()
        }
        return next({ path: '/', replace: true })
      }

      if (navigator.onLine === false && !authStore.initialized) {
        await synchronizeDesktopConnection().catch(() => {})
      }
      if (navigator.onLine === false && offlineItems().length) return localNavigation()

      // Initialize auth store if not already done
      if (!authStore.initialized) {
        try {
          await authStore.initialize()
        } catch (error) {
          logger.error('Auth initialization failed:', error)
          // If initialization fails, treat as unauthenticated
        }
      }

      // A connected Wi-Fi network does not guarantee a reachable server.
      if (authStore.serverUnavailable && offlineItems().length && !to.path.startsWith('/auth/')) {
        return localNavigation()
      }

      // Fresh-instance guard: until the deployment is installed, funnel every
      // route to the install wizard. Once installed, the wizard is redundant so
      // send it to the login page. Skip this gate for authenticated users so a
      // stale/false negative can never lock out a working install.
      if (authStore.isLoggedIn && to.path === '/install') {
        return next({ path: authStore.isSuperuser ? '/admin/settings' : '/', replace: true })
      }
      if (!authStore.isLoggedIn) {
        // Carry the result across this redirect only. Another tab may finish
        // the installation before the next navigation.
        const installed = to.redirectedFrom?.meta.installed ?? (await ensureInstalled())
        if (to.path === '/install') {
          if (installed) return next('/auth/login')
          to.meta.installStatusFailed = installed === null
          return next()
        }
        if (installed === false) {
          to.meta.installed = false
          return next('/install')
        }
      }

      // Check if route requires authentication
      const requiresAuth = to.matched.some((record) => record.meta.requiresAuth !== false)
      const requiresAdmin = to.matched.some((record) => record.meta.requiresAdmin === true)

      // An invitation is validated by the server, independently of public sign-up.
      if (to.name === 'register' && to.query.invite === undefined && !authStore.openRegistration) {
        return next({ path: '/auth/login', replace: true })
      }

      // Allow access to auth routes without authentication
      if (to.path.startsWith('/auth/')) {
        // If already authenticated and trying to access login, redirect to home
        if (authStore.isLoggedIn && to.path === '/auth/login') {
          next('/')
          return
        }
        next()
        return
      }

      // Check authentication for protected routes
      if (requiresAuth) {
        if (!authStore.isLoggedIn) {
          // Store intended destination for redirect after login
          const redirectPath = to.fullPath !== '/' ? to.fullPath : undefined
          next({
            path: '/auth/login',
            query: redirectPath ? { redirect: redirectPath } : {},
          })
          return
        }

        // Check admin access for admin routes
        if (requiresAdmin && !authStore.isSuperuser) {
          logger.warn('Access denied: Admin privileges required')
          next('/')
          return
        }
      }

      if (
        authStore.isLoggedIn &&
        authStore.user?.guid &&
        !to.meta.localOnly &&
        (to.meta.isHome || to.params.mediaType)
      ) {
        void preparePageLayout(to.params.mediaType)
      }

      // Allow navigation
      next()
    } catch (error) {
      logger.error('Router guard error:', error)
      // On error, redirect to login for safety
      next('/auth/login')
    }
  })

  // Handle navigation errors
  Router.onError((error) => {
    logger.error('Router error:', error)
  })

  return Router
})
