import { mount, flushPromises } from '@vue/test-utils'
import { ref, nextTick } from 'vue'
import { it, expect, vi } from 'vitest'
import { usePosterBadges } from 'src/features/library/artwork/usePosterBadges'

const mock = vi.hoisted(() => ({ post: vi.fn(), user: { guid: 'me' } }))
vi.mock('src/shared/api/client', () => ({ api: mock }))
vi.mock('src/shared/session/auth', () => ({ useAuthStore: () => mock }))
vi.mock('src/platform/authStorage', () => ({ getConfiguredServerUrl: () => '' }))

it('loads only visible local posters once and discards results after a user switch', async () => {
  vi.useFakeTimers()
  const observe = []
  vi.stubGlobal(
    'IntersectionObserver',
    class {
      constructor(cb) {
        observe.push(() => cb([{ isIntersecting: true }]))
      }
      observe() {}
      disconnect() {}
    },
  )
  let finish
  mock.post.mockImplementation(
    () =>
      new Promise((resolve) => {
        finish = resolve
      }),
  )
  const id = '11111111-2222-3333-4444-555555555555'
  const views = [id, id, 'external', id.replace('1', '2')].map((guid) =>
    mount({
      template: '<div />',
      setup() {
        const badges = usePosterBadges(ref({ $el: {} }), () => ({ guid }))
        return { badges }
      },
    }),
  )
  try {
    observe.slice(0, 3).forEach((fn) => fn())
    await nextTick()
    await vi.advanceTimersByTimeAsync(30)
    expect(mock.post).toHaveBeenCalledExactlyOnceWith('/api/overlays/badges', [id])
    mock.user.guid = 'different'
    finish({ data: { [id]: { progress: 42 } } })
    await flushPromises()
    expect(views[0].vm.badges).toBeNull()
  } finally {
    views.forEach((view) => view.unmount())
    vi.unstubAllGlobals()
    vi.useRealTimers()
  }
})
