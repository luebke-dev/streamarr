import { computed, watch } from 'vue'
import { seekRegions } from 'src/features/playback/controls/useSeekTimeline'

export function useSkipMarkers({
  markers,
  playbackPrefs,
  transcodeStartPosition,
  streamPosition,
  videoDuration,
  onSkip,
}) {
  const realPosition = computed(() => transcodeStartPosition.value + streamPosition.value)
  const regions = computed(() => seekRegions(markers.value, videoDuration.value))
  const active = (type) =>
    computed(() => {
      const pos = realPosition.value
      return (
        regions.value.find((row) => row.type === type && pos >= row.start && pos < row.end) || null
      )
    })
  const activeIntroMarker = active('intro')
  const outro = active('outro')
  const credits = active('credits')
  const showSkipIntro = computed(
    () => !!activeIntroMarker.value && playbackPrefs.value?.skip_intro_mode === 'button',
  )

  // One destination even if a credits marker overlaps an episode outro.
  function endTarget(mode) {
    const prefs = playbackPrefs.value
    const end =
      (prefs?.skip_credits_mode === mode && credits.value?.end) ||
      (prefs?.skip_outro_mode === mode && outro.value?.end)
    if (!end) return null
    // Detection rounds to tenths, but native players need the exact end time.
    return end >= videoDuration.value - 0.051 ? videoDuration.value : end
  }

  const automaticTarget = computed(
    () =>
      endTarget('auto') ??
      (playbackPrefs.value?.skip_intro_mode === 'auto' ? activeIntroMarker.value?.end : null),
  )
  function skipToPosition(seconds) {
    if (seconds != null) onSkip(seconds)
  }
  watch(automaticTarget, skipToPosition, { immediate: true })

  const creditsTarget = computed(() => endTarget('button'))
  function skipAction(t) {
    if (showSkipIntro.value) return [t('player.skipIntro'), activeIntroMarker.value.end]
    if (creditsTarget.value != null) return [t('player.skipCredits'), creditsTarget.value]
    return null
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
