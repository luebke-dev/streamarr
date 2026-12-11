import { describe, it, expect, vi } from 'vitest'
import { effectScope } from 'vue'
vi.mock('src/utils/desktopPlatform', () => ({ isDesktopApp: () => true }))
vi.mock('@tauri-apps/api/core', () => ({ invoke: vi.fn() }))
vi.mock('@tauri-apps/api/event', () => ({ listen: vi.fn().mockResolvedValue(() => {}) }))
import { invoke } from '@tauri-apps/api/core'
import { listen } from '@tauri-apps/api/event'
import { useNativePlayback } from 'src/composables/useNativePlayback'
it('subscribes to native state before sending the start command', async () => {
  const scope = effectScope()
  const player = scope.run(() => useNativePlayback())
  invoke.mockImplementation(async () => {
    expect(listen).toHaveBeenCalledWith('player:loaded', expect.any(Function))
    expect(listen).toHaveBeenCalledWith('player:state', expect.any(Function))
    return { item_guid: 'test' }
  })
  await player.start('test')
  expect(invoke).toHaveBeenCalledWith('play_media', expect.objectContaining({ itemGuid: 'test' }))
  await player.unsubscribe()
  scope.stop()
})
