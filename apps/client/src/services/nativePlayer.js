/**
 * The shell-independent native player boundary.
 *
 * ADR 001 drew this line for the desktop: the webview is UI chrome, and every frame of
 * video is decoded by a native player next to it. It named `src/services/nativePlayer.js`
 * as the place where the interface talks to that player. Until Android arrived there was
 * no such file — `useNativePlayback` called `invoke(...)` directly, which was fine with
 * exactly one shell and becomes a trap with two.
 *
 * So this module owns the seam, and the shells sit behind it:
 *
 *   ui  →  nativePlayer.js  →  nativePlayerTauri.js      (Tauri commands, mpv)
 *                           →  nativePlayerCapacitor.js  (Capacitor plugin, Media3)
 *
 * Two rules make the seam worth having:
 *
 * 1. **The interface asks, it never imports a shell.** No `.vue` file and no composable
 *    may import `@tauri-apps/api` or touch `window.Capacitor` for playback. Otherwise a
 *    third platform means hunting through components instead of writing one adapter.
 * 2. **An adapter is optional.** `getNativePlayer()` returns `null` on the web build, and
 *    every caller must treat that as "use the web player", not as an error. The web build
 *    is not a degraded native app; it is the reference implementation.
 *
 * # One contract, two negotiation styles
 *
 * The desktop shell negotiates playback itself: `play_media(itemGuid)` makes Rust ask
 * `/api/v1/play/{id}`, apply the profile's address pin and start mpv. The Android shell
 * does not: it is handed a URL that the web layer already resolved, because that layer
 * holds the device identity, the tokens and the server URL, and re-implementing the
 * negotiation in Kotlin would be a third copy of a rule that already exists twice.
 *
 * That difference is not hidden — it is declared, as `negotiation: 'shell' | 'ui'`, and
 * the caller branches on it. A single `start()` pretending to cover both would mean
 * either the desktop or the Android adapter silently ignores its argument.
 */

import { logger } from 'src/utils/logger'
import { createTauriAdapter } from 'src/services/nativePlayerTauri'
import { createCapacitorAdapter } from 'src/services/nativePlayerCapacitor'

/**
 * Version of the adapter contract below.
 *
 * Bumped when a method changes meaning or an event changes payload. Both adapters and the
 * composable that consumes them have to move together, and a number is cheaper to grep
 * than a comment.
 */
export const NATIVE_PLAYER_CONTRACT_VERSION = 1

/**
 * The events a native player may emit, in the order a playback produces them.
 *
 * Identical on both shells: the Capacitor plugin emits these literal names, so the
 * reducer in `useNativePlayback` is shared code rather than two parallel reducers that
 * drift. `player:error` is Android-only for now — mpv reports failures as rejected
 * commands — but it is listed here so the interface can subscribe without asking which
 * shell it is on.
 */
export const PLAYER_EVENTS = [
  'player:started',
  'player:loaded',
  'player:state',
  'player:ended',
  'player:stopped',
  'player:error',
  'player:seek',
  'player:party',
  'player:action',
  'player:back',
]

/** @type {null | (() => object)} */
let injectedFactory = null
/** @type {object | null | undefined} */
let cached

/**
 * Replaces adapter selection, for tests.
 *
 * The alternative — mocking `window.__TAURI_INTERNALS__` and `window.Capacitor` in every
 * spec — tests the detection instead of the behaviour under test, and would make the
 * adapters untestable without a real shell.
 */
export function setNativePlayerFactory(factory) {
  injectedFactory = factory
  cached = undefined
}

/** Forgets the resolved adapter, so the next lookup detects again. */
export function resetNativePlayer() {
  injectedFactory = null
  cached = undefined
}

/**
 * The adapter for the current shell, or `null` where there is none.
 *
 * Resolved once and cached: detection is a property of the runtime, not of the call, and
 * a per-call probe would let a half-loaded bridge answer "not there" and quietly send one
 * playback down the web path.
 */
export function getNativePlayer() {
  if (cached !== undefined) return cached

  const adapter = injectedFactory
    ? (injectedFactory() ?? null)
    : // Desktop first: a Tauri window never has a Capacitor bridge, and the check is a
      // property lookup rather than a network or async probe.
      (createTauriAdapter() ?? createCapacitorAdapter() ?? null)

  cached = adapter ? { ...adapter, contractVersion: NATIVE_PLAYER_CONTRACT_VERSION } : null
  if (!cached) {
    logger.debug('Kein nativer Player in dieser Laufzeitumgebung.')
  }
  return cached
}

/** Whether a native player exists here. The web build answers `false`. */
export function isNativePlaybackAvailable() {
  return getNativePlayer() !== null
}
