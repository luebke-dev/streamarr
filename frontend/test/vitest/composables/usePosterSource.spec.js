import { expect, it, vi } from 'vitest'
import { effectScope, ref } from 'vue'
import { flushPromises } from '@vue/test-utils'
import { usePosterSource } from 'src/composables/usePosterSource'

const get = vi.hoisted(() => vi.fn())
vi.mock('boot/axios', () => ({ api: { get } }))
vi.mock('src/utils/authStorage', () => ({ getServerUrl: () => 'https://server.example' }))

it('loads native server posters with auth and releases them on media change', async () => {
  const scope = effectScope()
  const path = ref('/api/overlays/serve/show?target=POSTER')
  const revokeObjectURL = vi.fn()
  vi.stubGlobal('URL', { createObjectURL: () => 'blob:poster', revokeObjectURL })
  try {
    get.mockResolvedValue({ data: new Blob(['image'], { type: 'image/jpeg' }) })
    const src = scope.run(() => usePosterSource(path))
    await flushPromises()
    expect(src.value).toBe('blob:poster')
    path.value = 'https://cdn.example/game.jpg'
    await flushPromises()
    expect(src.value).toBe(path.value)
    expect(revokeObjectURL).toHaveBeenCalledWith('blob:poster')
    expect(get).toHaveBeenCalledTimes(1)
  } finally {
    scope.stop()
    vi.unstubAllGlobals()
  }
})
