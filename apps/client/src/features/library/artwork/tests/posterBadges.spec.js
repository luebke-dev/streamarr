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
  const observed = new Set()
  const callbacks = []
  vi.stubGlobal(
    'IntersectionObserver',
    class {
      constructor(cb) {
        callbacks.push((entries) => cb(entries, this))
      }
      observe(el) {
        observed.add(el)
      }
      unobserve(el) {
        observed.delete(el)
      }
      disconnect() {
        observed.clear()
      }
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
        const badges = usePosterBadges(ref({ $el: document.createElement('div') }), () => ({
          guid,
        }))
        return { badges }
      },
    }),
  )
  try {
    expect(callbacks).toHaveLength(1)
    expect(observed.size).toBe(4)
    callbacks[0]([...observed].slice(0, 3).map((target) => ({ target, isIntersecting: true })))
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

it('batches Continue cards separately from normal posters of the same item', async () => {
  vi.useFakeTimers()
  mock.user.guid = 'me'
  mock.post.mockReset().mockImplementation(async (path, [id]) => ({
    data: { [id]: path.includes('continue_card') ? { show_year: true } : { local: true } },
  }))
  const observed = new Set()
  let intersect
  vi.stubGlobal(
    'IntersectionObserver',
    class {
      constructor(cb) {
        intersect = (entries) => cb(entries, this)
      }
      observe(el) {
        observed.add(el)
      }
      unobserve(el) {
        observed.delete(el)
      }
      disconnect() {
        observed.clear()
      }
    },
  )
  const guid = '00000000-1111-2222-3333-444444444444'
  const views = [true, false, true].map((continueCard) =>
    mount({
      template: '<div />',
      setup() {
        return {
          badges: usePosterBadges(
            ref({ $el: document.createElement('div') }),
            () => ({ guid }),
            continueCard,
          ),
        }
      },
    }),
  )
  try {
    intersect([...observed].map((target) => ({ target, isIntersecting: true })))
    await nextTick()
    await vi.advanceTimersByTimeAsync(30)
    expect(mock.post).toHaveBeenCalledTimes(2)
    expect(mock.post).toHaveBeenCalledWith('/api/overlays/badges?continue_card=true', [guid])
    expect(mock.post).toHaveBeenCalledWith('/api/overlays/badges', [guid])
    expect(views.map((view) => view.vm.badges)).toEqual([
      { show_year: true },
      { local: true },
      { show_year: true },
    ])
  } finally {
    views.forEach((view) => view.unmount())
    vi.unstubAllGlobals()
    vi.useRealTimers()
  }
})
