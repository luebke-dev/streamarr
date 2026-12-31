import { nativePlugin } from './plugin'
import { isAndroidApp } from 'src/platform/runtime'

// Only suppress the browser's media controls when the full native bridge exists.
export function androidAudioControls() {
  const plugin = isAndroidApp() && nativePlugin()
  return typeof plugin?.audioMedia === 'function' && typeof plugin.addListener === 'function'
    ? plugin
    : null
}

export function androidMediaVolume() {
  const plugin = nativePlugin()
  if (!plugin?.mediaVolume) return null
  return {
    read: () => plugin.mediaVolume({}),
    set: (step) => plugin.mediaVolume({ step }),
    listen: (update) => plugin.addListener('media:volume', update),
  }
}
