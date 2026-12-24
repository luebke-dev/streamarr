import { effectScope, nextTick, ref } from 'vue'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { useNativePlaybackExtras } from 'src/features/playback/native/useNativePlaybackExtras'

const send = vi.hoisted(() => vi.fn().mockResolvedValue(undefined))
vi.mock('src/platform/nativePlayer', () => ({ getNativePlayer: () => ({ playbackExtras: send }) }))

function player() {
  const props = {
    trickplayManifest: ref(null),
    previewSession: ref(null),
    cancelAdvance: ref(false),
    navigationControlState: ref({
      showEpisodeControls: true,
      hasPreviousEpisode: false,
      hasNextEpisode: false,
      nextEpisodeData: null,
    }),
    contentType: ref('episode'),
    uuid: ref('first'),
    qualityChoices: ref([]),
    selectedQuality: ref(0),
    sessionId: ref(null),
    nativePlayer: { state: ref({ itemGuid: 'first', loaded: true }) },
    nativeSurfaceRequested: ref(true),
  }
  const scope = effectScope()
  const { desktopNext } = scope.run(() => useNativePlaybackExtras(props))
  return { ...props, desktopNext, scope }
}

describe('episode controls on the native video surface', () => {
  let state
  afterEach(() => {
    state.scope.stop()
    send.mockClear()
  })

  it('updates both directions as neighbours arrive, even after cancelling autoplay', async () => {
    state = player()
    const navigation = state.navigationControlState
    const last = () => send.mock.lastCall[0]
    expect(last().navigation).toEqual({ previous: false, next: false })
    navigation.value = {
      ...navigation.value,
      hasNextEpisode: true,
      nextEpisodeData: { guid: 'second', title: 'Follow-up' },
    }
    await nextTick()
    expect(last().navigation).toEqual({ previous: false, next: true })
    expect(state.desktopNext.value.nextTitle).toBe('Follow-up')
    state.cancelAdvance.value = true
    await nextTick()
    expect(last().nextTitle).toBe('')
    expect(last().navigation.next).toBe(true)
    expect(state.desktopNext.value).toBeNull()
    navigation.value = { ...navigation.value, hasPreviousEpisode: true }
    await nextTick()
    expect(last().navigation).toEqual({ previous: true, next: true })
  })

  it('waits for the matching native item and clears both buttons for a standalone movie', async () => {
    state = player()
    send.mockClear()
    state.uuid.value = 'last'
    state.navigationControlState.value = {
      ...state.navigationControlState.value,
      hasPreviousEpisode: true,
    }
    await nextTick()
    expect(send).not.toHaveBeenCalled()
    state.nativePlayer.state.value.itemGuid = 'last'
    await nextTick()
    expect(send.mock.lastCall[0]).toMatchObject({
      itemGuid: 'last',
      navigation: { previous: true, next: false },
    })
    state.uuid.value = 'movie'
    state.contentType.value = 'movie'
    state.nativePlayer.state.value.itemGuid = 'movie'
    state.navigationControlState.value = { showEpisodeControls: false }
    await nextTick()
    expect(send.mock.lastCall[0]).not.toHaveProperty('navigation')
  })
})
