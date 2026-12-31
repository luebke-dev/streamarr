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
  expect(native.subscribe.mock.invocationCallOrder[0]).toBeLessThan(native.start.mock.invocationCallOrder[0])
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
