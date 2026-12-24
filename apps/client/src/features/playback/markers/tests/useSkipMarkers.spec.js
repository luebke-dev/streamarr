import { creditsMode, withCreditsMode } from 'src/features/playback/markers/skipPreferences'
import { describe, expect, it, vi } from 'vitest'
import { ref, nextTick } from 'vue'
import { useSkipMarkers } from 'src/features/playback/markers/useSkipMarkers'

function player(mode = 'auto') {
  const playbackPrefs = ref(
    mode && {
      skip_intro_mode: mode,
      skip_outro_mode: mode,
      skip_credits_mode: mode,
    },
  )
  const streamPosition = ref(0)
  const markers = ref([
    { marker_type: 'intro', start: 121.2, end: 152.3 },
    { marker_type: 'outro', start: 2611.1, end: 2650.1 },
  ])
  const onSkip = vi.fn()
  const controls = useSkipMarkers({
    markers,
    playbackPrefs,
    streamPosition,
    onSkip,
    transcodeStartPosition: ref(0),
    videoDuration: ref(2650.112),
  })
  return { ...controls, markers, streamPosition, playbackPrefs, onSkip }
}

describe('automatic playback skips', () => {
  it('skips the intro and reaches the actual episode end despite rounded marker times', async () => {
    const p = player()
    for (const t of [120, 122, 123, 153, 2612, 2613]) {
      p.streamPosition.value = t
      await nextTick()
    }
    expect(p.onSkip.mock.calls).toEqual([[152.3], [2650.112]])
  })

  it('honors preferences arriving inside an intro', async () => {
    const p = player(null)
    p.streamPosition.value = 130
    await nextTick()
    p.playbackPrefs.value = { skip_intro_mode: 'auto' }
    await nextTick()
    expect(p.onSkip).toHaveBeenCalledWith(152.3)
  })

  it('skips a movie credits marker without an episode outro', async () => {
    const p = player()
    p.markers.value = [{ marker_type: 'credits', start: 2500, end: 2650.1 }]
    p.streamPosition.value = 2501
    await nextTick()
    expect(p.onSkip.mock.calls).toEqual([[2650.112]])
  })

  it('skips movie credits only once even with an overlapping outro', async () => {
    const p = player()
    p.markers.value.push({ marker_type: 'credits', start: 2611.1 })
    p.streamPosition.value = 2612
    await nextTick()
    expect(p.onSkip.mock.calls).toEqual([[2650.112]])
  })

  it('preserves a scene following a short outro', async () => {
    const p = player()
    p.markers.value[1].end = 2630
    p.streamPosition.value = 2612
    await nextTick()
    expect(p.onSkip).toHaveBeenCalledWith(2630)
  })

  it.each(['button', 'disabled'])('does not seek in %s mode', async (mode) => {
    const p = player(mode)
    p.streamPosition.value = 130
    await nextTick()
    expect(p.showSkipIntro.value).toBe(mode === 'button')
    expect(p.onSkip).not.toHaveBeenCalled()
  })
})

describe('shared credits controls', () => {
  it('keeps different legacy settings until the user selects a shared value', () => {
    const old = {
      skip_intro_mode: 'auto',
      skip_credits_mode: 'button',
      skip_outro_mode: 'disabled',
    }
    expect(creditsMode(old)).toBeNull()
    const updated = withCreditsMode(old, 'auto')
    expect(creditsMode(updated)).toBe('auto')
    expect(updated.skip_intro_mode).toBe('auto')
    expect(creditsMode(old)).toBeNull()
  })

  it('offers the same endpoint for an episode and a movie', () => {
    const p = player('button')
    p.streamPosition.value = 2612
    expect(p.creditsTarget.value).toBe(2650.112)
    p.markers.value = [{ marker_type: 'credits', start: 2600, end: 2650.1 }]
    expect(p.creditsTarget.value).toBe(2650.112)
    p.markers.value[0].end = 2630
    expect(p.creditsTarget.value).toBe(2630)
    p.streamPosition.value = 2631
    expect(p.creditsTarget.value).toBeNull()
  })
})
