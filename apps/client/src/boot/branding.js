import { defineBoot } from '#q-app/wrappers'
import { api } from 'src/shared/api/client'
import { getConfiguredServerUrl, needsServerAddress } from 'src/platform/authStorage'
import { logger } from 'src/shared/utils/logger'
import { useAppearanceStore } from 'src/features/account/appearance/appearance'

export default defineBoot(() => {
  if (
    typeof document === 'undefined' ||
    location.pathname === '/controller' ||
    navigator.onLine === false ||
    needsServerAddress()
  )
    return

  // Public theme requests must not hold up the session or the first route.
  void loadBranding(getConfiguredServerUrl())
})

async function loadBranding(server) {
  try {
    const [configurationResponse, themeResponse] = await Promise.all([
      api.get('/api/branding/configuration'),
      api.get('/api/branding/themes/active', { validateStatus: (status) => status < 500 }),
    ])

    if (server !== getConfiguredServerUrl()) return
    useAppearanceStore().setServerTheme(
      configurationResponse.data || {},
      themeResponse.status === 200 ? themeResponse.data : null,
    )
  } catch (error) {
    logger.debug('Failed to load public branding theme:', error)
  }
}
