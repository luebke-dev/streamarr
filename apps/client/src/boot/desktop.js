import { defineBoot } from '#q-app/wrappers'
import { isDesktopApp, openExternalUrl } from 'src/platform/runtime'
import { logger } from 'src/shared/utils/logger'
import { watch } from 'vue'
import { useAuthStore } from 'src/shared/session/auth'
import { api } from 'src/shared/api/client'
import { registerDesktopControls, synchronizeDesktopConnection } from 'src/platform/desktop/desktopConnection'

function isExternalNavigation(url) {
  if (!['http:', 'https:', 'mailto:', 'tel:'].includes(url.protocol)) {
    return false
  }

  return url.protocol === 'mailto:' || url.protocol === 'tel:' || url.origin !== window.location.origin
}

function findAnchor(target) {
  return target?.closest?.('a[href]')
}

export default defineBoot(() => {
  if (!isDesktopApp()) return
  const auth = useAuthStore()
  watch(() => auth.isAuthenticated, (authenticated) => {
    synchronizeDesktopConnection().catch(()=>{})
    if (authenticated) registerDesktopControls(api).catch((error) => {
      logger.warn('[Desktop] Capability registration failed:', error)
    })
  }, { immediate: true })

  document.addEventListener('click', (event) => {
    const anchor = findAnchor(event.target)
    if (!anchor) return

    let url
    try {
      url = new URL(anchor.href, window.location.href)
    } catch {
      return
    }

    if (!isExternalNavigation(url)) return

    event.preventDefault()
    openExternalUrl(url.href).catch((error) => {
      logger.error('[Desktop] Failed to open external URL:', error)
    })
  })
})
