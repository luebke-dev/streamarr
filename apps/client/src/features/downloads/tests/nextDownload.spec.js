import { it, expect, vi } from 'vitest'
import { ref, effectScope, nextTick } from 'vue'
import { useNextDownload } from 'src/features/downloads/useNextDownload'

const mock = vi.hoisted(() => ({ start: vi.fn(), owner: 'alice' }))
vi.mock('src/shared/api/client', () => ({ api: { get: vi.fn() } }))
vi.mock('src/features/downloads/offline', () => ({
  useOfflineStore: () => ({ updateOfflineItem: vi.fn(async () => {}) }),
}))
vi.mock('src/platform/nativeOffline', () => ({ removeNativeDownload: vi.fn(async () => true) }))
vi.mock('src/features/downloads/offlineLibrary', () => ({
  offlineScope: () => mock.owner,
  offlineItem: vi.fn(),
  forgetDownload: vi.fn(),
}))
vi.mock('src/platform/runtime', () => ({ isAndroidApp: () => true }))
vi.mock('src/features/downloads/useOfflineDownload', async () => {
  const { computed } = await import('vue')
  return {
    useOfflineDownload: (target) => ({
      status: computed(() => (target.value ? 'ready' : 'idle')),
      allowed: computed(() => !!target.value),
      start: () => mock.start(target.value),
    }),
  }
})
it('only preloads for an opted-in account after stable playback, cancelling a skipped episode', async () => {
  vi.useFakeTimers()
  const scope = effectScope()
  try {
    const next = ref({ guid: 'two' })
    const status = ref('native-streaming')
    const id = ref('one')
    const setup = () => scope.run(() => useNextDownload(next, status, id))
    setup()
    await vi.advanceTimersByTimeAsync(16000)
    expect(mock.start).not.toHaveBeenCalled()
    localStorage.setItem('alice:next-wifi', '1')
    setup()
    await vi.advanceTimersByTimeAsync(12000)
    id.value = 'two'
    next.value = { guid: 'three' }
    await nextTick()
    await vi.advanceTimersByTimeAsync(16000)
    expect(mock.start.mock.calls).toEqual([['three']])
    next.value = { guid: 'four' }
    await nextTick()
    mock.owner = 'bob'
    await vi.advanceTimersByTimeAsync(16000)
    expect(mock.start).toHaveBeenCalledTimes(1)
  } finally {
    localStorage.removeItem('alice:next-wifi')
    scope.stop()
    vi.useRealTimers()
  }
})

it('stops at the requested count and only removes automatically saved episodes', async () => {
  const { api } = await import('src/shared/api/client')
  const { offlineItem } = await import('src/features/downloads/offlineLibrary')
  const { removeNativeDownload } = await import('src/platform/nativeOffline')
  mock.owner = 'alice'
  mock.start.mockClear()
  vi.useFakeTimers()
  const scope = effectScope()
  try {
    localStorage.setItem('alice:next-wifi', '1')
    localStorage.setItem('alice:next-count', '2')
    localStorage.setItem('alice:next-cleanup', '1')
    api.get.mockResolvedValue({ data: { next_episode: { guid: 'three' } } })
    const done = scope.run(() =>
      useNextDownload(ref({ guid: 'two' }), ref('native-streaming'), ref('one')),
    )
    await vi.advanceTimersByTimeAsync(16000)
    expect(mock.start.mock.calls).toEqual([['two'], ['three']])
    expect(api.get).toHaveBeenCalledTimes(1)
    expect(api.get.mock.calls[0][0]).toBe('/api/media/two/episode-navigation')
    offlineItem.mockReturnValue({ key: 'mine', type: 'episode' })
    await done('one')
    expect(removeNativeDownload).not.toHaveBeenCalled()
    offlineItem.mockReturnValue({ key: 'auto', automatic: true, type: 'episode' })
    await done('one')
    expect(removeNativeDownload).toHaveBeenCalledWith('auto')
  } finally {
    for (const key of ['count', 'wifi', 'cleanup']) localStorage.removeItem('alice:next-' + key)
    scope.stop()
    vi.useRealTimers()
  }
})
