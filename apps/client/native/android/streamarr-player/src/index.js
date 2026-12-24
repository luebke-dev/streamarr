/**
 * The JS side of the player plugin.
 *
 * The app does not import this file. It reaches the plugin through
 * `window.Capacitor.Plugins.StreamarrPlayer` (see `src/platform/android/nativePlayerCapacitor.js`),
 * which is a lazy proxy over the plugin headers the bridge registers natively — so the web
 * and desktop bundles never pull `@capacitor/core` in to talk to a plugin that is not in
 * them.
 *
 * The export exists anyway, because a Capacitor plugin package without a registration
 * entry point is a package that cannot be used from a normal Capacitor project, and this
 * one has to stay usable if the SPA is ever built as a Capacitor project directly.
 */
import { registerPlugin } from '@capacitor/core'

export const StreamarrPlayer = registerPlugin('StreamarrPlayer')

export default StreamarrPlayer
