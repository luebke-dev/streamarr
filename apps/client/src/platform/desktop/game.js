import { listen } from '@tauri-apps/api/event'
import { invoke } from '@tauri-apps/api/core'
import { logger } from 'src/shared/utils/logger'

// The desktop shell owns the GStreamer surface, input capture and SDL pads.
// Keep the command names and their wire payloads on this side of the bridge.
export const desktopGame = {
  network: () => invoke('game_network'),
  start: (request) => invoke('game_start', { request }),
  stop: (runId) => invoke('game_stop', { runId }),
  state: () => invoke('game_state'),
  stats: () => invoke('game_stats'),
  resize: (width, height) => invoke('game_resize', { width, height }),
  fullscreen: () => invoke('game_toggle_fullscreen'),
  keepActive: () => invoke('game_keep_active'),
  input: (message, physical) =>
    invoke('game_input', physical ? { message, physical } : { message }),
  resumeInput: () =>
    invoke('game_resume_input').catch((error) => logger.debug('Game input', error)),
  quality: (params) => invoke('game_quality', params),
  volume: (gain) => invoke('game_volume', { gain }),
  overlay: (layout) => invoke('game_overlay', { layout }),
  hud: (hud) => invoke('game_hud', { hud }),
  probe: () => invoke('game_input_probe'),
  handoff: () => invoke('game_handoff'),
  couch: (wall, request) => invoke('game_couch', { request: { wall, ...request } }),
}

// If either subscription fails, the other one must not survive the view.
export async function listenDesktopGame(picture, menu) {
  const removePicture = await listen('game:picture', ({ payload }) => picture(payload))
  try {
    const removePad = await listen('game:pad-menu', ({ payload }) => menu(payload))
    return () => {
      removePicture()
      removePad()
    }
  } catch (error) {
    removePicture()
    throw error
  }
}

export async function desktopNetwork() {
  const network = (await desktopGame.network().catch(() => null)) || navigator.connection?.type
  return ['wifi', 'ethernet', 'cellular'].includes(network) ? network : null
}
