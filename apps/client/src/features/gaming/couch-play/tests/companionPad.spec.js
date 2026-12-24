import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { shallowMount } from '@vue/test-utils'
import { nextTick } from 'vue'
import { neutral, readGamepad } from 'src/features/gaming/controllers/gamepads'
import { connectController } from '../couchController'
import PhoneGamepad from '../PhoneGamepad.vue'

vi.mock('vue-i18n', () => ({ useI18n: () => ({ t: (key) => key, locale: { value: 'en-US' } }) }))
const native = vi.hoisted(() => ({ start: vi.fn(), listen: vi.fn(), stop: vi.fn() }))
vi.mock('src/platform/android/game', () => ({
  setAndroidGameMode: native.start,
  listenAndroidPad: native.listen,
}))
const button = (index, down = true) => ({
  id: 'USB gamepad',
  connected: true,
  mapping: 'standard',
  index: 4,
  axes: [0, 0, 0, 0],
  buttons: neutral.buttons.map((_, i) => ({ pressed: down && index === i })),
})
let pads, frame, page, socket, connection
beforeEach(() => {
  pads = []
  vi.stubGlobal('requestAnimationFrame', (fn) => {
    frame = fn
    return 1
  })
  vi.stubGlobal('cancelAnimationFrame', vi.fn())
  vi.stubGlobal(
    'WebSocket',
    class {
      static OPEN = 1
      readyState = 1
      bufferedAmount = 0
      send = vi.fn()
      close = vi.fn()
      constructor() {
        socket = this
      }
    },
  )
  Object.defineProperty(navigator, 'getGamepads', { configurable: true, value: () => pads })
})
afterEach(() => {
  page?.unmount()
  page = null
  connection?.close()
  delete navigator.getGamepads
  vi.unstubAllGlobals()
  vi.clearAllMocks()
})
const events = () => socket.send.mock.calls.map(([packet]) => JSON.parse(packet))
function join(android = false) {
  const ready = vi.fn()
  connection = connectController(
    { origin: 'https://controller.example', id: 'aabbccdd00112233', ticket: 'test' },
    ready,
    vi.fn(),
  )
  expect(native.listen).not.toHaveBeenCalled()
  socket.onmessage({ data: JSON.stringify({ player: 3 }) })
  expect(ready).toHaveBeenCalledWith({ player: 3 })
  page = shallowMount(PhoneGamepad, {
    global: { mocks: { $t: (key) => key }, stubs: { TouchGamepad: false, TouchActions: false } },
    props: { player: 3, android, temporary: true, onInput: connection.input },
  })
}
it('maps only the first connected controller to the approved seat and releases it on unplug', async () => {
  join()
  pads = [button(0), { ...button(1), index: 5 }]
  frame()
  frame()
  await nextTick()
  expect(page.text()).toContain('party.couch.padConnected')
  expect(events()).toEqual([{ type: 'gamepadbutton', index: 0, pressed: true }])
  pads = []
  frame()
  expect(events().at(-1)).toEqual({ type: 'gamepadbutton', index: 0, pressed: false })
  expect(native.start).not.toHaveBeenCalled()
  page.findComponent({ name: 'TouchGamepad' }).vm.$emit('input', readGamepad(button(1)))
  expect(events().at(-1)).toEqual({ type: 'gamepadbutton', index: 1, pressed: true })
})
it('keeps touch input when the physical controller is idle or disconnected', () => {
  join()
  pads = [{ ...button(3), axes: [0, 0, 0, -0.5] }]
  frame()
  const touch = page.findComponent({ name: 'TouchGamepad' })
  touch.vm.$emit('input', { ...readGamepad(button(0)), sticks: [1, 0, 0, 0] })
  frame()
  expect(events()).toEqual([
    { type: 'gamepadbutton', index: 3, pressed: true },
    { type: 'gamepadaxis', stick: 1, axis: 1, value: -0.5 },
    { type: 'gamepadbutton', index: 0, pressed: true },
    { type: 'gamepadaxis', stick: 0, axis: 0, value: 1 },
  ])
  pads = []
  frame()
  expect(events().slice(-2)).toEqual([
    { type: 'gamepadbutton', index: 3, pressed: false },
    { type: 'gamepadaxis', stick: 1, axis: 1, value: 0 },
  ])
  touch.vm.$emit('input', neutral)
  expect(events().at(-1)).toMatchObject({ stick: 0, value: 0 })
})
it('releases buttons on blur, pauses in settings and waits for held keys to be released', async () => {
  join()
  pads = [button(9)]
  frame()
  window.dispatchEvent(new Event('blur'))
  expect(events().at(-1)).toMatchObject({ index: 9, pressed: false })
  frame()
  expect(events()).toHaveLength(2)
  window.dispatchEvent(new Event('focus'))
  frame()
  expect(events().at(-1)).toMatchObject({ index: 9, pressed: true })
  const settings = page.findAllComponents({ name: 'QBtn' })[0]
  settings.vm.$emit('click')
  await nextTick()
  expect(events().at(-1)).toMatchObject({ index: 9, pressed: false })
  frame()
  page.findComponent({ name: 'QDialog' }).vm.$emit('update:modelValue', false)
  frame()
  expect(events()).toHaveLength(4)
  pads = [button(9, false)]
  frame()
  pads = [button(2)]
  frame()
  expect(events().at(-1)).toMatchObject({ index: 2, pressed: true })
})
it('registers Android before discovery, keeps brief edges and ignores WebView duplicates and other slots', () => {
  let input
  native.listen.mockImplementationOnce((fn) => {
    input = fn
    return native.stop
  })
  native.start.mockImplementationOnce(() => input({ ...readGamepad(button(1)), player: 0 }))
  join(true)
  input({ ...neutral, player: 0 })
  input({ ...readGamepad(button(2)), player: 1 })
  pads = [button(3)]
  frame()
  expect(events()).toEqual([
    { type: 'gamepadbutton', index: 1, pressed: true },
    { type: 'gamepadbutton', index: 1, pressed: false },
  ])
  input({ ...readGamepad(button(6)), player: 0 })
  expect(events().at(-1)).toMatchObject({ type: 'gamepadtrigger', index: 0, value: 255 })
  input({ disconnected: true, player: 0 })
  expect(events().at(-1)).toMatchObject({ type: 'gamepadtrigger', index: 0, value: 0 })
  input({ ...readGamepad(button(4)), player: 0 })
  page.unmount()
  page = null
  expect(events().at(-1)).toMatchObject({ index: 4, pressed: false })
  expect(native.stop).toHaveBeenCalledOnce()
  expect(native.start).toHaveBeenLastCalledWith(false)
  const before = events()
  input({ ...readGamepad(button(5)), player: 0 })
  expect(events()).toEqual(before)
})

it('releases the held button before closing the session and ignores further input', () => {
  join()
  pads = [button(9)]
  frame()
  connection.close()
  frame()
  expect(events()).toEqual([
    { type: 'gamepadbutton', index: 9, pressed: true },
    { type: 'gamepadbutton', index: 9, pressed: false },
  ])
  expect(socket.close).toHaveBeenCalledOnce()
  expect(socket.send.mock.invocationCallOrder.at(-1)).toBeLessThan(
    socket.close.mock.invocationCallOrder[0],
  )
})

it('does not replay a held touch when a physical pad reports after the app returns', async () => {
  join()
  expect(page.find('[data-tv-game]').exists()).toBe(true)
  const touch = page.get('button.key-0')
  touch.element.setPointerCapture = vi.fn()
  await touch.trigger('pointerdown', { pointerId: 7 })
  expect(events()).toEqual([{ type: 'gamepadbutton', index: 0, pressed: true }])
  const hidden = vi.spyOn(document, 'hidden', 'get').mockReturnValue(true)
  try {
    connection.release()
    document.dispatchEvent(new Event('visibilitychange'))
    hidden.mockReturnValue(false)
    document.dispatchEvent(new Event('visibilitychange'))
    pads = [button(1)]
    frame()
    expect(events().slice(1)).toEqual([
      { type: 'gamepadbutton', index: 0, pressed: false },
      { type: 'gamepadbutton', index: 1, pressed: true },
    ])
  } finally {
    hidden.mockRestore()
  }
})
