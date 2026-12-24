import { onScopeDispose, ref, watch } from 'vue'
import { getNativePlayer } from 'src/platform/nativePlayer'

import { playbackRetryDelays as desktopRetryDelays } from 'src/features/playback/usePlaybackRetry'
import { seekRegions } from 'src/features/playback/controls/useSeekTimeline'
export { desktopRetryDelays }

// Own exactly one pending episode. Rust removes it on consumption, so an
// asynchronous cancellation cannot tear down the new active playback.
export function preloadWindow(duration, position, markers, rate = 1) {
  if (!(duration > position) || !(position >= 0)) return false
  const lead = 25 * Math.max(1, rate)
  const near = (start) => start > 0 && position >= start - lead && position <= start + 5
  return (
    near(duration) ||
    seekRegions(markers, duration).some(({ type, start }) => type !== 'intro' && near(start))
  )
}
export function useDesktopContinuity({
  player,
  guid,
  next,
  enabled,
  release,
  fail,
  markers,
  downloaded,
  recoveryHeight,
}) {
  const retry = ref(0)
  let pending,
    timer,
    watchdog,
    lastTime = Date.now(),
    lastPosition = 0,
    recovering = false
  let stableSince = 0,
    target = 0,
    paused = false,
    disposed = false
  function discard() {
    const old = pending
    pending = null
    if (!old) return
    old.promise
      .then(async (session) => {
        if (session && (await old.adapter.cancelPreload(old.id)) && session.session_id)
          await release(session.session_id, session.play_token)
      })
      .catch(() => {})
  }
  function recover(stalled = false) {
    const state = player.state.value
    if (!enabled() || disposed || state.ended || state.itemGuid !== guid.value) return false
    if (recovering || timer) return true
    if (retry.value >= desktopRetryDelays.length) {
      clearInterval(watchdog)
      watchdog = null
      fail(state.error)
      return true
    }
    if (!retry.value || (state.loaded && state.position > 0)) {
      target = state.position || state.startPosition || target
      paused = state.paused
    }
    discard()
    stableSince = 0
    const id = guid.value
    timer = setTimeout(async () => {
      timer = null
      if (disposed || id !== guid.value || !enabled() || player.state.value.ended) return
      recovering = true
      try {
        const height =
          stalled && state.loaded && state.bufferedSeconds < 0.5 ? recoveryHeight?.() : null
        if (height) await player.restartAt(target, height)
        else await player.restartAt(target)
        if (paused && !disposed && id === guid.value) await player.setPaused(true)
      } catch {
        /* retry below after the command has settled */
      } finally {
        recovering = false
        lastTime = Date.now()
      }
      if (!disposed && guid.value === id && player.state.value.error) recover()
    }, desktopRetryDelays[retry.value++])
    return true
  }
  function tick() {
    const s = player.state.value
    const now = Date.now()
    if (!enabled() || s.itemGuid !== guid.value || s.ended || recovering) {
      lastTime = now
      return
    }
    if (!s.active || s.paused) {
      lastTime = now
      if (s.paused && pending) discard()
      return
    }
    if (s.loaded && s.position !== lastPosition) {
      lastPosition = s.position
      lastTime = now
      if (!stableSince) stableSince = now
      if (now - stableSince > 15000) retry.value = 0
      if (timer) {
        clearTimeout(timer)
        timer = null
        retry.value = 0
      }
    } else if (now - lastTime > (s.loaded ? 15000 : 35000)) return recover(true)
    prepare()
  }
  function prepare(force = false) {
    const s = player.state.value
    if (!enabled() || s.itemGuid !== guid.value || !s.loaded || s.ended || s.paused || recovering)
      return
    const inside = force || preloadWindow(s.duration, s.position, markers.value, s.rate)
    const id = next()
    if (
      pending &&
      (pending.id !== id || s.position < pending.position - 5 || Date.now() - pending.at > 80000)
    )
      discard()
    if (id && !pending && inside && !downloaded?.(id)) {
      const adapter = getNativePlayer()
      if (adapter?.preload)
        pending = {
          id,
          adapter,
          at: Date.now(),
          position: s.position,
          promise: adapter.preload(id).catch(() => null),
        }
    }
  }
  watch(
    () => player.state.value.position,
    () => prepare(),
    { flush: 'sync' },
  )
  async function ready(id) {
    if (pending?.id === id)
      await Promise.race([pending.promise, new Promise((resolve) => setTimeout(resolve, 1500))])
  }
  watch(guid, (id) => {
    if (pending?.id !== id) discard()
    clearTimeout(timer)
    timer = null
    retry.value = target = lastPosition = stableSince = 0
    lastTime = Date.now()
  })
  watch(
    () => player.state.value.active && enabled(),
    (active) => {
      if (active && enabled() && !watchdog) {
        lastTime = Date.now()
        watchdog = setInterval(tick, 1000)
      }
    },
  )
  watch(
    () => player.summary.value,
    (session) => {
      if (session && pending?.id === session.item_guid) discard()
    },
  )
  onScopeDispose(() => {
    disposed = true
    clearTimeout(timer)
    clearInterval(watchdog)
    discard()
  })
  return { retry, recover, discard, prepare, ready }
}
