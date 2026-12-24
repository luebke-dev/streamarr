import { afterEach, expect, it, vi } from 'vitest'
import {
  createPairing,
  parsePairing,
  deliverPairing,
  pollPairing,
  pollLocalPairing,
  pairingServer,
} from 'src/services/qrPairing'
import QRCode from 'qrcode'
import jsQR from 'jsqr'
import { approveDevicePairing } from 'src/services/deviceService'
import { api } from 'src/shared/api/client'

vi.mock('src/shared/api/client', () => ({ api: { post: vi.fn() } }))
vi.mock('src/services/mediaComponentsService', () => ({ getMyDevices: vi.fn() }))

it('sends only the slot ID and public challenge to the approving server', async () => {
  const receiver = await createPairing()
  const scanned = await parsePairing(receiver.qr)
  const { signal } = new AbortController()
  api.post.mockResolvedValueOnce({ data: { grant: 'temporary' } })
  expect(await approveDevicePairing(scanned, signal)).toBe('temporary')
  expect(api.post).toHaveBeenCalledExactlyOnceWith(
    '/api/auth/qr/approve',
    { challenge: receiver.challenge, slot: Buffer.from(receiver.slot).toString('hex') },
    { signal },
  )
})

const server = 'https://private.example.test'
const grant = 'x'.repeat(43)
afterEach(() => {
  vi.unstubAllGlobals()
  vi.useRealTimers()
})

it('scans a real QR and exchanges only a padded encrypted envelope through Link', async () => {
  const device = await createPairing()
  const image = QRCode.create(device.qr).modules
  const size = (image.size + 8) * 5
  const pixels = new Uint8ClampedArray(size * size * 4).fill(255)
  for (let y = 0; y < image.size; y++)
    for (let x = 0; x < image.size; x++)
      if (image.get(y, x)) {
        for (let dy = 0; dy < 5; dy++)
          for (let dx = 0; dx < 5; dx++) {
            const offset = 4 * ((20 + y * 5 + dy) * size + 20 + x * 5 + dx)
            pixels.fill(0, offset, offset + 3)
          }
      }
  const scanned = jsQR(pixels, size, size)
  const phone = await parsePairing(scanned.data)
  expect(phone.code).toEqual(device.code)
  expect(device.qr).not.toContain(device.verifier)
  let envelope
  const send = vi.fn(async (url, options) => {
    expect(url).toBe('https://api.streamarr.luebke.dev/v1/qr/exchange')
    expect(options.credentials).toBe('omit')
    expect(options.referrerPolicy).toBe('no-referrer')
    expect(options.headers).toEqual({ 'Content-Type': 'text/plain' })
    const body = options.body
    if (body.length === 32) {
      expect(body).toEqual(device.slot)
      return envelope ? new Response(envelope) : new Response(null, { status: 204 })
    }
    expect(body.length).toEqual(572)
    expect(body.slice(0, 32)).toEqual(device.slot)
    for (const secret of [grant, server, device.verifier, device.qr, device.challenge])
      expect(Buffer.from(body).toString()).not.toContain(secret)
    envelope = body.slice(32)
    return new Response()
  })
  vi.stubGlobal('fetch', send)
  expect(await pollPairing(device)).toBeNull()
  await deliverPairing(phone, server, grant)
  expect(await pollPairing(device)).toEqual({ server, grant, verifier: device.verifier })
  envelope[23] ^= 1
  await expect(pollPairing(device)).rejects.toThrow()
})

it('rejects expired scans, invalid codes and unsafe destinations', async () => {
  const device = await createPairing()
  for (const value of [
    'http://example.test',
    'https://foo@example.test',
    'https://example.test/#secret',
  ])
    expect(() => pairingServer(value)).toThrow()
  await expect(parsePairing('https://example.test')).rejects.toThrow()
  vi.useFakeTimers()
  vi.advanceTimersByTime(121000)
  await expect(parsePairing(device.qr)).rejects.toThrow()
  await expect(deliverPairing(device, server, grant)).rejects.toThrow()
  await expect(pollPairing(device)).rejects.toThrow()
})

it('collects browser approvals from the same origin even when the relay is unavailable', async () => {
  const pair = await createPairing()
  const send = vi.fn(async (url, options) => {
    expect(url).toBe('/api/auth/qr/pending')
    expect(options.mode).toBe('same-origin')
    expect(options.credentials).toBe('omit')
    expect(options.redirect).toBe('error')
    expect(JSON.parse(options.body)).toEqual({ verifier: pair.verifier })
    return Response.json({ grant })
  })
  vi.stubGlobal('fetch', send)
  expect(await pollLocalPairing(pair)).toEqual({
    server: window.location.origin,
    verifier: pair.verifier,
    grant,
  })
  expect(send).toHaveBeenCalledTimes(1)
})
