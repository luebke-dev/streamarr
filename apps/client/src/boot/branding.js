import { defineBoot } from '#q-app/wrappers'
import { api } from 'src/shared/api/client'
import { needsServerAddress } from 'src/platform/authStorage'
import { logger } from 'src/shared/utils/logger'
import { applyBranding } from 'src/shared/utils/brandingTheme'

export default defineBoot(async () => {
  if (
    typeof document === 'undefined' ||
    location.pathname === '/controller' ||
    navigator.onLine === false ||
    needsServerAddress()
  )
    return

  try {
    const [configurationResponse, themeResponse] = await Promise.all([
      api.get('/api/branding/configuration'),
      api.get('/api/branding/themes/active', { validateStatus: (status) => status < 500 }),
    ])

    applyBranding(
      configurationResponse.data || {},
      themeResponse.status === 200 ? themeResponse.data : null,
    )
  } catch (error) {
    logger.debug('Failed to load public branding theme:', error)
  }
})
