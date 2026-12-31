import { nativePlugin } from './plugin'
import { logger } from 'src/shared/utils/logger'

// Android delivers button edges, including taps shorter than a browser poll.
// Feed them directly to the shared reader and keep the latest axes for repeats.
export function androidPlayerPads(onChange) {
  const plugin = nativePlugin()
  if (!plugin?.addListener) return null
  const pads = new Map()
  let closed = false
  const listener = Promise.resolve(
    plugin.addListener(
      'player:pad',
      ({ player, reset, disconnected, buttons, sticks, triggers }) => {
        if (closed) return
        if (reset) pads.clear()
        else if (!Number.isInteger(player)) return
        else if (disconnected) pads.delete(player)
        else if (buttons && sticks) {
          pads.set(player, {
            index: player,
            mapping: 'standard',
            buttons,
            axes: sticks,
            triggers: triggers?.map((t) => t / 255),
          })
        }
        onChange()
      },
    ),
  ).catch((e) => logger.warn('Android controller listener unavailable', e))
  return {
    read: () => Array.from(pads.values()),
    close() {
      closed = true
      pads.clear()
      void listener
        .then((handle) => handle?.remove())
        .catch((e) => logger.warn('Controller cleanup failed', e))
    },
  }
}
