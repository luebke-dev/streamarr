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

it('asks for physical hero pixels and keeps the previous frame until rotation completes', async () => {
  wrapper.unmount()
  vi.useFakeTimers()
  try {
    let resize
    const disconnect = vi.fn()
    vi.stubGlobal('devicePixelRatio', 2.5)
    vi.stubGlobal(
      'ResizeObserver',
      class {
        constructor(callback) {
          resize = callback
        }
        observe() {}
        disconnect = disconnect
      },
    )
    wrapper = mount(LiveGamePreview, {
      props: { sessionId: 'running', ticket: 'first', hero: true },
    })
    let bounds = { width: 400, height: 225 }
    vi.spyOn(wrapper.element, 'getBoundingClientRect').mockImplementation(() => bounds)
    intersect(true)
    expect(sockets[0].url).toBe(
      'wss://server.example/api/coordinator-ws/running/preview?width=1000&height=563&fps=30',
    )
    await sockets[0].onmessage({ data: new Blob(['jpeg']) })
    resize()
    await vi.advanceTimersByTimeAsync(400)
    expect(sockets).toHaveLength(1)
    bounds = { width: 800, height: 450 }
    await wrapper.setProps({ ticket: 'fresh' })
    resize()
    resize()
    await vi.advanceTimersByTimeAsync(400)
    expect(sockets).toHaveLength(2)
    expect(sockets[1].url).toContain('/preview?width=2000&height=1125')
    expect(sockets[1].protocols).toEqual(['coordinator', 'fresh'])
    expect(sockets[0].close).toHaveBeenCalledOnce()
    expect(wrapper.element.width).toBe(frame.width)
    intersect(false)
    resize()
    await vi.advanceTimersByTimeAsync(400)
    expect(sockets).toHaveLength(2)
    wrapper.unmount()
    expect(disconnect).toHaveBeenCalledOnce()
  } finally {
    vi.useRealTimers()
  }
})

it('selects a fresh hero profile on cellular handoff and never requests video for small cards', async () => {
  vi.useFakeTimers()
  const connection = new EventTarget()
  connection.type = 'wifi'
  vi.stubGlobal('VideoDecoder', class {})
  vi.stubGlobal('EncodedVideoChunk', class {})
  vi.stubGlobal('navigator', { connection })
  try {
    intersect(true)
    expect(sockets[0].url.endsWith('/preview')).toBe(true)
    wrapper.unmount()
    wrapper = mount(LiveGamePreview, {
      props: { sessionId: 'parked', ticket: 'secret', hero: true },
    })
    intersect(true)
    expect(sockets[1].url).toContain('fps=30&codec=h264')
    connection.type = 'cellular'
    connection.dispatchEvent(new Event('change'))
    await vi.advanceTimersByTimeAsync(500)
    expect(sockets[1].close).toHaveBeenCalledOnce()
    expect(sockets[2].url).toContain('fps=12&codec=h264')
    wrapper.unmount()
    connection.dispatchEvent(new Event('change'))
    await vi.advanceTimersByTimeAsync(500)
    expect(sockets).toHaveLength(3)
  } finally {
    vi.useRealTimers()
  }
})

it('decodes shared AVC from the first keyframe and keeps the canvas when falling back to JPEG', async () => {
  wrapper.unmount()
  let decoder
  vi.stubGlobal(
    'VideoDecoder',
    class {
      constructor(opts) {
        this.options = opts
        decoder = this
      }
      configure = vi.fn()
      decode = vi.fn()
      close = vi.fn()
    },
  )
  vi.stubGlobal(
    'EncodedVideoChunk',
    class {
      constructor(init) {
        Object.assign(this, init)
      }
    },
  )
  let paint
  vi.stubGlobal('requestAnimationFrame', (fn) => {
    paint = fn
    return 1
  })
  wrapper = mount(LiveGamePreview, {
    props: { sessionId: 'running', ticket: 'secret', hero: true },
  })
  intersect(true)
  const ws = sockets[0]
  expect(ws.binaryType).toBe('arraybuffer')
  const delta = new Uint8Array([0, 0, 42]).buffer
  await ws.onmessage({ data: delta })
  expect(decoder).toBeUndefined()
  const idr = new Uint8Array([0, 7, 1, 66, 192, 32, 255, 225, 0, 2, 4]).buffer
  await ws.onmessage({ data: idr })
  await ws.onmessage({ data: delta })
  expect(decoder.configure).toHaveBeenCalledWith(
    expect.objectContaining({ codec: 'avc1.42c020', description: new Uint8Array(idr, 2, 7) }),
  )
  expect(decoder.decode.mock.calls.map(([packet]) => packet.type)).toEqual(['key', 'delta'])
  const old = { close: vi.fn() }
  decoder.options.output(old)
  decoder.options.output(frame)
  expect(old.close).toHaveBeenCalledOnce()
  paint()
  expect(drawImage).toHaveBeenCalledWith(frame, 0, 0)
  expect(frame.close).toHaveBeenCalledOnce()
  decoder.options.error()
  expect(decoder.close).toHaveBeenCalledOnce()
  expect(ws.close).toHaveBeenCalledOnce()
  expect(sockets[1].url).not.toContain('codec=h264')
  expect(wrapper.element.width).toBe(frame.width)
  await sockets[1].onmessage({ data: new Blob(['jpeg']) })
  expect(drawImage).toHaveBeenCalledTimes(2)
  expect(createImageBitmap).toHaveBeenCalledOnce()
  await ws.onmessage({ data: idr })
  expect(decoder.decode).toHaveBeenCalledTimes(2)
})

it('paints a still only once while visible and closes its socket despite ticket renewal', async () => {
  await wrapper.setProps({ still: true })
  intersect(true)
  await sockets[0].onmessage({ data: new Blob(['image']) })
  expect(drawImage).toHaveBeenCalledOnce()
  expect(sockets[0].close).toHaveBeenCalledOnce()
  expect(wrapper.element.width).toBe(384)
  await wrapper.setProps({ ticket: 'renewed' })
  expect(sockets).toHaveLength(1)
  intersect(false)
  expect(wrapper.element.width).toBe(0)
  intersect(true)
  expect(sockets).toHaveLength(2)
  await wrapper.setProps({ still: false })
  expect(sockets).toHaveLength(3)
  expect(sockets[1].close).toHaveBeenCalledOnce()
})
