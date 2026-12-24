import { mount } from '@vue/test-utils'
import { expect, it, vi } from 'vitest'
import PairingCode from 'src/features/auth/PairingCode.vue'

vi.mock('src/shared/devices/qrPairing', () => ({
  createPairing: async () => ({ qr: 'test', code: '123456', expires: Date.now() + 120000 }),
  pollLocalPairing: async () => null,
  pollPairing: async () => null,
}))

it('keeps the QR bitmap sharp without forcing its pixel dimensions on the login column', async () => {
  const context = vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue({
    createImageData: (w, h) => ({ data: new Uint8ClampedArray(w * h * 4) }),
    clearRect: vi.fn(),
    putImageData: vi.fn(),
  })
  const wrapper = mount(PairingCode, {
    props: { login: vi.fn() },
    global: { mocks: { $t: (key) => key }, stubs: { QBtn: true } },
  })
  try {
    await vi.waitFor(() => expect(wrapper.text()).toContain('123456'))
    const canvas = wrapper.get('canvas').element
    expect(canvas.width).toBe(440)
    expect(canvas.height).toBe(canvas.width)
    expect(canvas.style.width).toBe('')
    expect(canvas.style.height).toBe('')
  } finally {
    wrapper.unmount()
    context.mockRestore()
  }
})
