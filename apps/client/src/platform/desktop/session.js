import { invoke } from '@tauri-apps/api/core'
import { isDesktopApp } from 'src/platform/runtime'
import { logger } from 'src/shared/utils/logger'

export async function handTokensToShell(data) {
  if (!isDesktopApp() || !data || typeof data !== 'object') return
  if (!data.access_token && !data.refresh_token) return
  try {
    await invoke('store_tokens', {
      tokens: {
        access_token: data.access_token,
        refresh_token: data.refresh_token,
        token_type: data.token_type,
        expires_in: data.expires_in,
      },
    })
  } catch (error) {
    // Not fatal to the request that produced the tokens, but it must not be silent: a
    // session that is not stored is one that vanishes on restart, which is the exact
    // bug this whole path exists to prevent.
    logger.error('Token konnten nicht im Schlüsselbund gespeichert werden:', error)
  }
}

export async function forgetShellTokens() {
  if (!isDesktopApp()) return
  try {
    await invoke('forget_tokens')
  } catch (error) {
    logger.error('Token konnten nicht entfernt werden:', error)
  }
}
