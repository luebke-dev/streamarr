import { mount } from '@vue/test-utils'
import { effectScope } from 'vue'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { useInterval } from '../useInterval'

beforeEach(() => vi.useFakeTimers())
afterEach(() => vi.useRealTimers())

it('stops polling with its owner scope and ignores a late start from an old request', () => {
  const scope = effectScope()
  const tick = vi.fn()
  const poller = scope.run(() => useInterval(tick, 100))
  poller.start()
  poller.start()
  vi.advanceTimersByTime(100)
  expect(tick).toHaveBeenCalledOnce()
  scope.stop()
  expect(poller.isActive.value).toBe(false)
  poller.start()
  vi.advanceTimersByTime(200)
  expect(tick).toHaveBeenCalledOnce()
  expect(vi.getTimerCount()).toBe(0)
})

it('allows an immediate callback to stop its own timer and restart while mounted', () => {
  const tick = vi.fn(() => poller.stop())
  let poller
  const wrapper = mount({
    setup() {
      poller = useInterval(tick, 100, { immediate: true, runImmediately: true })
      return () => null
    },
  })
  try {
    expect(tick).toHaveBeenCalledOnce()
    expect(poller.isActive.value).toBe(false)
    poller.start()
    expect(tick).toHaveBeenCalledTimes(2)
    vi.advanceTimersByTime(300)
    expect(tick).toHaveBeenCalledTimes(2)
  } finally {
    wrapper.unmount()
  }
})
