/**
 * Skip-markers composable for the play page.
 *
 * Owns the reactive bookkeeping for intro / outro / credits skip
 * regions: which region (if any) the current playback position is
 * inside, the show-button computeds, and the auto-skip watcher that
 * jumps the player past the region when the user has chosen 'auto'
 * for that marker mode.
 *
 * Inputs (refs/computed):
 *   - markers: ref to the markers payload
 *       (shape: { markers: [{marker_type,start,end}], outro_start,
 *                outro_end, credits_start, credits_end })
 *   - playbackPrefs: ref to the user preferences
 *       (shape: { skip_intro_mode, skip_outro_mode, skip_credits_mode })
 *   - transcodeStartPosition: ref<number>
 *   - streamPosition: ref<number>
 *   - videoDuration: ref<number>
 *   - onSkip: (seconds: number) => void  — invoked for both auto-skip
 *       and the manual skipToPosition action.
 */

import { computed, watch } from 'vue'

export function useSkipMarkers({
  markers,
  playbackPrefs,
  transcodeStartPosition,
  streamPosition,
  videoDuration,
  onSkip,
}) {
  const realPosition = computed(() => transcodeStartPosition.value + streamPosition.value)

  // Find which intro region (if any) the current position is in
  const activeIntroMarker = computed(() => {
    if (!markers.value?.markers) return null
    const pos = realPosition.value
    return (
      markers.value.markers.find(
        (m) => m.marker_type === 'intro' && pos >= m.start && pos < m.end,
      ) || null
    )
  })

  const inIntroRegion = computed(() => activeIntroMarker.value !== null)

  const inOutroRegion = computed(() => {
    if (!markers.value?.outro_start || !markers.value?.outro_end) return false
    return (
      realPosition.value >= markers.value.outro_start &&
      realPosition.value < markers.value.outro_end
    )
  })

  const inCreditsRegion = computed(() => {
    const { credits_start: start, credits_end: end } = markers.value || {}
    return start != null && realPosition.value >= start && (end == null || realPosition.value < end)
  })

  // Show skip button only in "button" mode
  const showSkipIntro = computed(
    () => inIntroRegion.value && playbackPrefs.value?.skip_intro_mode === 'button',
  )
  const showSkipOutro = computed(
    () => inOutroRegion.value && playbackPrefs.value?.skip_outro_mode === 'button',
  )
  const showSkipCredits = computed(
    () => inCreditsRegion.value && playbackPrefs.value?.skip_credits_mode === 'button',
  )

  // The detector rounds to tenths of a second. Native players use the
  // exact duration to distinguish episode completion from an ordinary seek.
  const endTarget = (end) => {
    const duration = videoDuration.value
    return duration > 0 && end >= duration - 0.051 ? duration : end
  }

  // Preferences and markers can arrive after playback has entered a region.
  // Choose one destination even when both end markers describe the same scene.
  const automaticTarget = computed(() => {
    const prefs = playbackPrefs.value
    if (inCreditsRegion.value && prefs?.skip_credits_mode === 'auto')
      return endTarget(markers.value.credits_end ?? videoDuration.value) || null
    if (inOutroRegion.value && prefs?.skip_outro_mode === 'auto')
      return endTarget(markers.value.outro_end)
    if (inIntroRegion.value && prefs?.skip_intro_mode === 'auto')
      return activeIntroMarker.value.end
    return null
  })
  watch(automaticTarget, (target) => {
    if (target != null) onSkip(target)
  }, { immediate: true })

  const creditsTarget = computed(() => {
    if (showSkipCredits.value) return endTarget(markers.value.credits_end ?? videoDuration.value) || null
    if (showSkipOutro.value) return endTarget(markers.value.outro_end)
    return null
  })

  function skipAction(t) {
    if (showSkipIntro.value) return [t('player.skipIntro'), activeIntroMarker.value.end]
    if (creditsTarget.value != null) return [t('player.skipCredits'), creditsTarget.value]
    return null
  }

  const skipToPosition = (seconds) => {
    if (seconds != null) onSkip(seconds)
  }

  return {
    realPosition,
    activeIntroMarker,
    showSkipIntro,
    creditsTarget,
    skipAction,
    skipToPosition,
  }
}
