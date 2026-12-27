import { describe, expect, it, vi } from 'vitest'
import { nextTick, ref } from 'vue'
import { usePlaybackStatus } from 'src/features/playback/usePlaybackStatus'

function setup() {
  const currentPlayback = ref({})
  const wsStore = {
    currentPlayback,
    updatePlaybackStatus: vi.fn((status) => {
      currentPlayback.value = status
    }),
    clearPlaybackStatus: vi.fn(() => {
      currentPlayback.value = {}
    }),
  }
  const nativeState = ref({ active: false })
  const nativeVolume = ref(0.5)
  const uuid = ref('episode')
  const status = usePlaybackStatus({
    wsStore,
    uuid,
    contentType: ref('episode'),
    contentInfo: ref({ title: 'Pilot' }),
    nativeState,
    nativeVolume,
  })
  return { status, wsStore, uuid, nativeState, nativeVolume }
}

describe('playback status', () => {
  it('clears a finished video once and ignores further decoder updates until replay', async () => {
    const { wsStore, nativeState, nativeVolume } = setup()
    nativeState.value = {
      active: true,
      loaded: true,
      itemGuid: 'episode',
      position: 59,
      duration: 60,
    }
    await nextTick()
    nativeState.value = { ...nativeState.value, position: 60, ended: true }
    await nextTick()
    nativeState.value.paused = true
    nativeVolume.value = 0.9
    await nextTick()
    expect(wsStore.currentPlayback.value).toEqual({})
    expect(wsStore.clearPlaybackStatus).toHaveBeenCalledOnce()
    nativeState.value = { ...nativeState.value, position: 0, ended: false, paused: false }
    await nextTick()
    expect(wsStore.currentPlayback.value.isPlaying).toBe(true)
  })

  it('distinguishes paused video at zero from a blocked start', () => {
    const { wsStore, status } = setup()
    const frame = { position: 0, duration: 60, volume: 1, isPlaying: false }
    status.publish(frame)
    expect(wsStore.updatePlaybackStatus).not.toHaveBeenCalled()
    status.publish({ ...frame, isPlaying: true })
    status.publish(frame)
    expect(wsStore.updatePlaybackStatus).toHaveBeenCalledTimes(2)
    expect(wsStore.currentPlayback.value.isPlaying).toBe(false)
  })

  it('coalesces frames but sends seeks, volume, pause and episode changes', () => {
    const { status, wsStore, uuid } = setup()
    const frame = { position: 2, duration: 60, volume: 1, isPlaying: true }
    status.publish(frame)
    status.publish({ ...frame, position: 2.9 })
    expect(wsStore.updatePlaybackStatus).toHaveBeenCalledTimes(1)
    status.publish({ ...frame, position: 40 })
    status.publish({ ...frame, position: 40, volume: 0 })
    status.publish({ ...frame, position: 40, volume: 0, isPlaying: false })
    uuid.value = 'next'
    status.publish({ ...frame, position: 40, volume: 0, isPlaying: false })
    expect(wsStore.updatePlaybackStatus).toHaveBeenCalledTimes(5)
    expect(wsStore.currentPlayback.value.mediaGuid).toBe('next')
  })

  it('uses the native item and clears only when leaving active native playback', async () => {
    const { wsStore, nativeState, nativeVolume } = setup()
    nativeVolume.value = 0
    await nextTick()
    expect(wsStore.clearPlaybackStatus).not.toHaveBeenCalled()
    nativeState.value = {
      active: true,
      loaded: true,
      itemGuid: 'actual',
      position: 12,
      duration: 60,
    }
    await nextTick()
    expect(wsStore.currentPlayback.value).toMatchObject({
      mediaGuid: 'actual',
      mediaTitle: 'Pilot',
      isPlaying: true,
      volume: 0,
    })
    nativeState.value.paused = true
    await nextTick()
    expect(wsStore.currentPlayback.value.isPlaying).toBe(false)
    nativeState.value.active = false
    await nextTick()
    nativeVolume.value = 1
    await nextTick()
    expect(wsStore.clearPlaybackStatus).toHaveBeenCalledTimes(1)
  })
})
