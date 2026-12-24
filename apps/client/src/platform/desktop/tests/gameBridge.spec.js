import { expect, it, vi } from 'vitest'
import { listenDesktopGame } from 'src/platform/desktop/game'
import { listen } from '@tauri-apps/api/event'

vi.mock('@tauri-apps/api/event', () => ({ listen: vi.fn() }))

it('releases the first event binding if registration of the second fails', async () => {
  const remove = vi.fn()
  listen.mockResolvedValueOnce(remove).mockRejectedValueOnce(new Error('unavailable'))
  await expect(listenDesktopGame(vi.fn(), vi.fn())).rejects.toThrow('unavailable')
  expect(remove).toHaveBeenCalledOnce()
})
