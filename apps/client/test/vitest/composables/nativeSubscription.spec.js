import { it, expect, vi } from 'vitest'
import { effectScope } from 'vue'
const native = vi.hoisted(() => ({
  contractVersion: 1,
  subscribe: vi.fn().mockResolvedValue(() => {}),
  start: vi.fn().mockResolvedValue({ item_guid: 'test' }),
}))
vi.mock('src/services/nativePlayer', () => ({
  getNativePlayer: () => native,
  NATIVE_PLAYER_CONTRACT_VERSION: 1,
}))
import { useNativePlayback } from 'src/composables/useNativePlayback'

it('subscribes to native state before sending the start command', async () => {
  const scope = effectScope()
  const player = scope.run(() => useNativePlayback())
  await player.start('test')
  expect(native.subscribe).toHaveBeenCalledOnce()
  expect(native.start).toHaveBeenCalledWith('test', null)
  expect(native.subscribe.mock.invocationCallOrder[0]).toBeLessThan(native.start.mock.invocationCallOrder[0])
  await player.unsubscribe()
  scope.stop()
})
