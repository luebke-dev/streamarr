import { mount } from '@vue/test-utils'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import LiveGamePreview from 'src/features/gaming/sessions/LiveGamePreview.vue'

vi.mock('src/platform/authStorage', () => ({ getServerUrl: () => 'https://server.example' }))

let wrapper, intersect, sockets, drawImage, frame
beforeEach(() => {
  sockets = []
  vi.stubGlobal(
    'IntersectionObserver',
    class {
      constructor(cb) {
        intersect = (visible) => cb([{ isIntersecting: visible }])
      }
      observe() {}
      disconnect() {}
    },
  )
  vi.stubGlobal(
    'WebSocket',
    class {
      constructor(url, protocols) {
        this.url = url
        this.protocols = protocols
        sockets.push(this)
      }
      close = vi.fn()
    },
  )
  frame = { width: 384, height: 108, close: vi.fn() }
  vi.stubGlobal('createImageBitmap', vi.fn().mockResolvedValue(frame))
  drawImage = vi.fn()
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue({ drawImage })
  vi.spyOn(document, 'hidden', 'get').mockReturnValue(false)
  wrapper = mount(LiveGamePreview, { props: { sessionId: 'running', ticket: 'first' } })
})
afterEach(() => {
  wrapper.unmount()
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

it('only connects for a visible card and rotates tickets without interrupting playback', async () => {
  expect(sockets).toHaveLength(0)
  intersect(true)
  expect(sockets[0].url).toBe('wss://server.example/api/coordinator-ws/running/preview')
  expect(sockets[0].protocols).toEqual(['coordinator', 'first'])
  await sockets[0].onmessage({ data: new Blob(['jpeg']) })
  expect(drawImage).toHaveBeenCalledWith(frame, 0, 0)
  expect(frame.close).toHaveBeenCalledOnce()
  await wrapper.setProps({ ticket: 'second' })
  expect(sockets).toHaveLength(1)
  sockets[0].onclose()
  expect(sockets[1].protocols).toEqual(['coordinator', 'second'])
  intersect(false)
  expect(sockets[1].close).toHaveBeenCalledOnce()
  expect(wrapper.element.width).toBe(0)
})
it('discards late and overlapping images when the app is backgrounded', async () => {
  intersect(true)
  const pending = sockets[0].onmessage({ data: new Blob() })
  const next = sockets[0].onmessage({ data: new Blob() })
  vi.spyOn(document, 'hidden', 'get').mockReturnValue(true)
  document.dispatchEvent(new Event('visibilitychange'))
  await Promise.all([pending, next])
  expect(createImageBitmap).toHaveBeenCalledOnce()
  expect(drawImage).not.toHaveBeenCalled()
  expect(frame.close).toHaveBeenCalledOnce()
  expect(sockets[0].close).toHaveBeenCalledOnce()
})
it('falls back without reconnecting in a loop and closes on unmount', async () => {
  intersect(true)
  sockets[0].onclose()
  expect(sockets).toHaveLength(1)
  await wrapper.setProps({ ticket: 'second' })
  wrapper.unmount()
  expect(sockets[1].close).toHaveBeenCalledOnce()
})
