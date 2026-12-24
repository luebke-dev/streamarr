import { mount, flushPromises } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'
import { QBtn } from 'quasar'
import BroadcastInputs from '../BroadcastInputs.vue'

vi.mock('vue-i18n', () => ({ useI18n: () => ({ t: (key) => key, locale: { value: 'en-US' } }) }))
let wrapper
afterEach(() => {
  wrapper?.unmount()
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

it('releases the local settings preview immediately on Android leave without reopening it on return', async () => {
  const stop = vi.fn()
  const video = new MediaStream()
  video.getTracks = () => [{ stop }]
  const capture = vi.fn().mockResolvedValue(video)
  vi.stubGlobal('navigator', {
    mediaDevices: {
      getUserMedia: capture,
      enumerateDevices: vi.fn().mockResolvedValue([]),
    },
  })
  vi.spyOn(HTMLVideoElement.prototype, 'play').mockResolvedValue()
  wrapper = mount(BroadcastInputs, {
    global: { stubs: { QExpansionItem: { template: '<div><slot /></div>' } } },
  })
  expect(capture).not.toHaveBeenCalled()
  await wrapper.findAllComponents(QBtn)[0].trigger('click')
  await flushPromises()
  expect(wrapper.get('video').element.srcObject).toBe(video)
  expect(stop).not.toHaveBeenCalled()
  window.dispatchEvent(new Event('streamarr-stop-capture'))
  expect(stop).toHaveBeenCalledOnce()
  expect(wrapper.get('video').element.srcObject).toBeNull()
  document.dispatchEvent(new Event('visibilitychange'))
  expect(capture).toHaveBeenCalledTimes(1)
})
