import { mount } from '@vue/test-utils'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { qrFrame } from 'src/shared/devices/tests/qrFrame'
import { createPairing } from 'src/shared/devices/qrPairing'
import { approveDevicePairing } from 'src/shared/devices/deviceApi'
import { takeController } from 'src/features/gaming/couch-play/couchController'
import QrScanner from '../QrScanner.vue'

const router = vi.hoisted(() => ({ push: vi.fn() }))
vi.mock('vue-router', () => ({ useRouter: () => router }))
vi.mock('src/shared/devices/deviceApi', () => ({ approveDevicePairing: vi.fn() }))
vi.mock('src/platform/authStorage', () => ({ getServerUrl: () => 'https://home.example.test' }))
const invite = 'https://guest.example.test:8443/controller#0123456789abcdef.join.test.only'
const dialog = {
  name: 'QDialog',
  props: ['modelValue'],
  emits: ['show', 'before-hide', 'update:modelValue'],
  template: '<div v-if="modelValue"><slot/></div>',
}
const stop = vi.fn()
const stream = new MediaStream()
stream.getTracks = () => [{ stop }]
const camera = vi.fn()
let page
beforeEach(() => {
  vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
  camera.mockResolvedValue(stream)
  vi.stubGlobal('navigator', { mediaDevices: { getUserMedia: camera } })
})
afterEach(() => {
  page?.unmount()
  page = null
  takeController()
  vi.unstubAllGlobals()
  vi.useRealTimers()
  vi.resetAllMocks()
})

async function scan(value, deviceLogin = false) {
  page = mount(QrScanner, {
    props: { deviceLogin },
    global: { mocks: { $t: (key) => key }, stubs: { QDialog: dialog } },
  })
  expect(camera).not.toHaveBeenCalled()
  await page.get('button').trigger('click')
  const { pixels, size } = qrFrame(value)
  const video = page.get('video').element
  Object.defineProperties(video, {
    play: { value: vi.fn().mockResolvedValue() },
    videoWidth: { value: size },
    videoHeight: { value: size },
    readyState: { value: 4 },
  })
  const canvas = page.get('canvas').element
  canvas.getContext = () => ({
    canvas,
    drawImage: vi.fn(),
    getImageData: () => ({ data: pixels }),
    beginPath: vi.fn(),
    moveTo: vi.fn(),
    lineTo: vi.fn(),
    closePath: vi.fn(),
    stroke: vi.fn(),
    fill: vi.fn(),
  })
  page.getComponent(dialog).vm.$emit('show')
  await vi.waitFor(() => expect(camera).toHaveBeenCalledTimes(1))
  expect(camera.mock.calls[0][0].audio).toBe(false)
}

it.each([false, true])(
  'uses a controller QR without a login API call (profile scanner %s)',
  async (deviceLogin) => {
    let link
    router.push.mockImplementation(() => {
      link = takeController()
    })
    await scan(invite, deviceLogin)
    await vi.waitFor(() => expect(stop).toHaveBeenCalledTimes(1))
    await vi.advanceTimersByTimeAsync(800)
    expect(router.push).toHaveBeenCalledExactlyOnceWith({ name: 'couch-controller' })
    expect(link).toEqual({
      origin: 'https://guest.example.test:8443',
      id: '0123456789abcdef',
      ticket: 'join.test.only',
      app: true,
    })
    expect(takeController()).toBeNull()
    expect(approveDevicePairing).not.toHaveBeenCalled()
  },
)

it('rejects login codes at the signed-out controller entry point', async () => {
  const pair = await createPairing()
  await scan(pair.qr)
  await vi.advanceTimersByTimeAsync(850)
  expect(page.get('[role="status"]').text()).toBe('auth.qrInvalid')
  expect(page.text()).not.toContain('auth.qrApprove')
  expect(router.push).not.toHaveBeenCalled()
  expect(approveDevicePairing).not.toHaveBeenCalled()
})

it('requires explicit approval for login even when the profile scanner reads a valid code', async () => {
  const pair = await createPairing()
  await scan(pair.qr, true)
  await vi.waitFor(() => expect(page.text()).toContain(pair.code), { timeout: 3000 })
  expect(approveDevicePairing).not.toHaveBeenCalled()
  approveDevicePairing.mockRejectedValueOnce({ response: { status: 403 } })
  await page
    .findAll('button')
    .find((b) => b.text() === 'auth.qrApprove')
    .trigger('click')
  await vi.waitFor(() => expect(page.get('[role="status"]').text()).toBe('auth.qrLinkRequired'))
  expect(approveDevicePairing).toHaveBeenCalledTimes(1)
  expect(router.push).not.toHaveBeenCalled()
})

it('cancels the pending controller transition when the dialog is dismissed', async () => {
  await scan(invite)
  await vi.waitFor(() => expect(stop).toHaveBeenCalledOnce())
  page.getComponent(dialog).vm.$emit('before-hide')
  await vi.advanceTimersByTimeAsync(1000)
  expect(router.push).not.toHaveBeenCalled()
  expect(approveDevicePairing).not.toHaveBeenCalled()
})

it('releases a camera opened after leaving the scanner', async () => {
  const pending = Promise.withResolvers()
  camera.mockReturnValueOnce(pending.promise)
  await scan(invite)
  page.unmount()
  page = null
  pending.resolve(stream)
  await vi.waitFor(() => expect(stop).toHaveBeenCalledOnce())
  expect(router.push).not.toHaveBeenCalled()
})

it.each(['pagehide', 'streamarr-stop-capture'])(
  'stops scanning on %s before the next video frame',
  async (event) => {
    const pending = Promise.withResolvers()
    camera.mockReturnValueOnce(pending.promise)
    await scan(invite)
    window.dispatchEvent(new Event(event))
    pending.resolve(stream)
    await vi.waitFor(() => expect(stop).toHaveBeenCalledOnce())
    await vi.advanceTimersByTimeAsync(1000)
    expect(page.find('video').exists()).toBe(false)
    expect(router.push).not.toHaveBeenCalled()
  },
)
