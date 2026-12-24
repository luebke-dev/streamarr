import { mount } from '@vue/test-utils'
import { h, KeepAlive, nextTick, ref } from 'vue'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { usePageRefresh } from 'src/shared/composables/usePageRefresh'

let wrapper
let hidden

beforeEach(() => {
  vi.useFakeTimers()
  hidden = vi.spyOn(document, 'hidden', 'get').mockReturnValue(false)
})

afterEach(() => {
  wrapper?.unmount()
  vi.restoreAllMocks()
  vi.useRealTimers()
})

function show(read, options) {
  const active = ref(true)
  const panel = {
    setup() {
      usePageRefresh(read, 5000, options)
      return () => h('div')
    },
  }
  wrapper = mount({
    render: () => h(KeepAlive, () => (active.value ? h(panel) : null)),
  })
  return active
}

it('waits for a previous read and respects an unsaved form before refreshing again', async () => {
  const pending = Promise.withResolvers()
  const read = vi.fn().mockReturnValueOnce(pending.promise)
  let edited = false
  show(read, { enabled: () => !edited })
  expect(read).not.toHaveBeenCalled()
  await vi.advanceTimersByTimeAsync(20000)
  expect(read).toHaveBeenCalledOnce()
  edited = true
  pending.resolve()
  await vi.advanceTimersByTimeAsync(5000)
  expect(read).toHaveBeenCalledOnce()
  edited = false
  await vi.advanceTimersByTimeAsync(5000)
  expect(read).toHaveBeenCalledTimes(2)
})

it('resumes once after a hidden tab or cached route becomes visible and stops on unmount', async () => {
  const read = vi.fn()
  const pause = vi.fn()
  hidden.mockReturnValue(true)
  const active = show(read, { immediate: true, pause })
  await vi.advanceTimersByTimeAsync(20000)
  expect(read).not.toHaveBeenCalled()
  hidden.mockReturnValue(false)
  document.dispatchEvent(new Event('visibilitychange'))
  await nextTick()
  expect(read).toHaveBeenCalledOnce()
  active.value = false
  await nextTick()
  expect(pause).toHaveBeenCalledOnce()
  await vi.advanceTimersByTimeAsync(15000)
  expect(read).toHaveBeenCalledOnce()
  active.value = true
  await nextTick()
  await vi.advanceTimersByTimeAsync(5000)
  expect(read).toHaveBeenCalledTimes(3)
  wrapper.unmount()
  wrapper = null
  document.dispatchEvent(new Event('visibilitychange'))
  await vi.advanceTimersByTimeAsync(20000)
  expect(read).toHaveBeenCalledTimes(3)
})

it('loads the whole view on return and uses the cheaper read between visits', async () => {
  const full = vi.fn()
  const poll = vi.fn()
  show(poll, { immediate: true, onShow: full })
  await vi.advanceTimersByTimeAsync(10000)
  expect(full).toHaveBeenCalledOnce()
  expect(poll).toHaveBeenCalledTimes(2)
  hidden.mockReturnValue(true)
  document.dispatchEvent(new Event('visibilitychange'))
  await vi.advanceTimersByTimeAsync(10000)
  expect(poll).toHaveBeenCalledTimes(2)
  hidden.mockReturnValue(false)
  document.dispatchEvent(new Event('visibilitychange'))
  expect(full).toHaveBeenCalledTimes(2)
  expect(poll).toHaveBeenCalledTimes(2)
})
