import { it, expect, vi } from 'vitest'
import { effectScope } from 'vue'
const native = vi.hoisted(() => ({
  contractVersion: 2,
  subscribe: vi.fn().mockResolvedValue(() => {}),
  stop: vi.fn().mockResolvedValue(null),
  start: vi.fn().mockResolvedValue({ item_guid: 'test' }),
}))
vi.mock('src/platform/nativePlayer', () => ({
  getNativePlayer: () => native,
  NATIVE_PLAYER_CONTRACT_VERSION: 2,
}))
import { useNativePlayback } from 'src/features/playback/native/useNativePlayback'

it('subscribes to native state before sending the start command', async () => {
  const scope = effectScope()
  const player = scope.run(() => useNativePlayback())
  await player.start('test')
  expect(native.subscribe).toHaveBeenCalledOnce()
  expect(native.start).toHaveBeenCalledWith('test', null, {
    gameOverlay: false,
    qualityHeight: null,
    localOnly: false,
  })
  expect(native.subscribe.mock.invocationCallOrder[0]).toBeLessThan(
    native.start.mock.invocationCallOrder[0],
  )
  await player.unsubscribe()
  scope.stop()
})

it('releases the session when a native startup error races the acknowledgement', async () => {
  const scope = effectScope()
  const releaseSession = vi.fn()
  const player = scope.run(() => useNativePlayback({ releaseSession }))
  native.start.mockImplementationOnce(async () => {
    const [notify] = native.subscribe.mock.lastCall
    notify({ name: 'player:error', payload: { message: 'Player could not open' } })
    notify({ name: 'player:started', payload: { item_guid: 'test' } })
    return { item_guid: 'test', session_id: 'session', play_token: 'ticket' }
  })
  await expect(player.start('test')).rejects.toThrow('Player could not open')
  expect(player.state.value.active).toBe(false)
  expect(releaseSession).toHaveBeenCalledWith('session', 'ticket')
  expect(native.stop).toHaveBeenCalledOnce()
  await player.start('test')
  expect(player.state.value.active).toBe(true)
  expect(player.state.value.error).toBeNull()
  await player.unsubscribe()
  scope.stop()
})

it('shares a pending listener and cleans it up even when the scope closes during subscribe', async () => {
  const scope = effectScope()
  const player = scope.run(() => useNativePlayback())
  const pending = Promise.withResolvers()
  const off = vi.fn()
  native.subscribe.mockClear().mockReturnValueOnce(pending.promise)
  native.start.mockClear()
  const start = player.start('pending')
  const same = player.subscribe()
  const [notify] = native.subscribe.mock.calls[0]
  scope.stop()
  pending.resolve(off)
  await Promise.all([start, same])
  notify({ name: 'player:started', payload: { item_guid: 'pending' } })
  expect(native.subscribe).toHaveBeenCalledOnce()
  expect(off).toHaveBeenCalledOnce()
  expect(native.start).not.toHaveBeenCalled()
  expect(player.state.value.active).toBe(false)
})

it('allows a retry after listener setup fails and ignores events after detach', async () => {
  const scope = effectScope()
  const player = scope.run(() => useNativePlayback())
  native.subscribe.mockRejectedValueOnce(new Error('listener unavailable'))
  await expect(player.subscribe()).rejects.toThrow('listener unavailable')
  await player.subscribe()
  const [notify] = native.subscribe.mock.lastCall
  await player.unsubscribe()
  notify({ name: 'player:error', payload: { message: 'late error' } })
  expect(player.state.value.error).toBeNull()
  scope.stop()
})

it('does not reopen the player on a late seek when a newer stop was requested', async () => {
  const scope = effectScope()
  const releaseSession = vi.fn()
  const player = scope.run(() => useNativePlayback({ releaseSession }))
  native.start
    .mockClear()
    .mockResolvedValueOnce({ item_guid: 'first', session_id: 'old', play_token: 'ticket' })
  await player.start('first')
  const stopped = Promise.withResolvers()
  native.stop.mockReturnValueOnce(stopped.promise)
  const seek = player.restartAt(100)
  const stop = player.stop()
  stopped.resolve(null)
  await Promise.all([seek, stop])
  expect(native.start).toHaveBeenCalledOnce()
  expect(releaseSession).toHaveBeenCalledOnce()
  scope.stop()
})

it('releases only the obsolete session if a later native start already succeeded', async () => {
  const scope = effectScope()
  const releaseSession = vi.fn()
  const player = scope.run(() => useNativePlayback({ releaseSession }))
  const pending = Promise.withResolvers()
  const started = Promise.withResolvers()
  const second = { item_guid: 'second', session_id: 'new', play_token: 'fresh' }
  native.start
    .mockImplementationOnce(() => {
      started.resolve()
      return pending.promise
    })
    .mockResolvedValueOnce(second)
  try {
    const first = player.start('first')
    await started.promise
    await player.start('second')
    pending.resolve({ item_guid: 'first', session_id: 'old', play_token: 'expired' })
    await first
    expect(releaseSession).toHaveBeenCalledExactlyOnceWith('old', 'expired')
    expect(player.summary.value).toEqual(second)
    expect(player.state.value.itemGuid).toBe('second')
  } finally {
    scope.stop()
  }
})
