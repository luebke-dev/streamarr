import { isServerAddress } from 'src/shared/utils/serverAddress'
import { exchangePairingEnvelope as exchange } from 'src/platform/desktop/shellTransport'

// Streamarr Link only forwards fixed-size ciphertext. Never use the authenticated
// axios instance here: cookies, access tokens and device headers must stay local.
const encode = (s) => new TextEncoder().encode(s)
const random = (length) => crypto.getRandomValues(new Uint8Array(length))
const hex = (bytes) => Array.from(bytes, (b) => b.toString(16).padStart(2, '0')).join('')
const hash = async (value) => new Uint8Array(await crypto.subtle.digest('SHA-256', encode(value)))
const ttl = 120000

export function pairingServer(value) {
  if (!isServerAddress(value)) throw new Error('Invalid server')
  const url = new URL(value)
  return url.href.replace(/\/+$/, '')
}

export async function createPairing() {
  const verifier = hex(random(32))
  const challenge = hex(await hash(verifier))
  const qr = 'streamarr:pair:1:' + hex(random(32)) + ':' + challenge + ':' + (Date.now() + ttl)
  return { ...(await parsePairing(qr)), qr, verifier }
}

export async function parsePairing(qr) {
  const match = /^streamarr:pair:1:([a-f0-9]{64}):([a-f0-9]{64}):(\d{13})$/.exec(qr)
  if (!match) throw new Error('Invalid QR')
  const expires = Number(match[3])
  if (expires <= Date.now() || expires > Date.now() + ttl + 15000) throw new Error('Expired QR')
  const slot = await hash('slot:' + qr)
  const code = String(new DataView(slot.buffer).getUint32(0) % 1000000).padStart(6, '0')
  const key = await crypto.subtle.importKey('raw', await hash('key:' + qr), 'AES-GCM', false, [
    'encrypt',
    'decrypt',
  ])
  return { slot, slotId: hex(slot), code, expires, key, challenge: match[2] }
}

export async function deliverPairing(pair, server, grant, signal) {
  const message = encode(JSON.stringify({ server: pairingServer(server), grant }))
  if (message.length > 512 || Date.now() >= pair.expires) throw new Error('Invalid grant')
  const padded = new Uint8Array(512).fill(32)
  padded.set(message)
  const iv = random(12)
  const sealed = await crypto.subtle.encrypt(
    { name: 'AES-GCM', iv, additionalData: pair.slot },
    pair.key,
    padded,
  )
  const body = new Uint8Array(572)
  body.set(pair.slot)
  body.set(iv, 32)
  body.set(new Uint8Array(sealed), 44)
  await exchange(body, signal)
}

// The browser already knows its server. Keep the private proof on that origin,
// even when the phone approved through a different Link address.
export async function pollLocalPairing(pair, signal) {
  if (Date.now() >= pair.expires) throw new Error('Expired QR')
  const response = await fetch('/api/auth/qr/pending', {
    method: 'POST',
    mode: 'same-origin',
    credentials: 'omit',
    redirect: 'error',
    cache: 'no-store',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ verifier: pair.verifier }),
    signal,
  })
  if (response.status === 404 || response.status === 405) return pollPairing(pair, signal)
  if (!response.ok) throw new Error('Approval unavailable')
  const { grant } = await response.json()
  if (grant === null) return null
  if (typeof grant !== 'string' || !/^[\w-]{43}$/.test(grant)) throw new Error('Invalid grant')
  return { server: window.location.origin, grant, verifier: pair.verifier }
}

export async function pollPairing(pair, signal) {
  if (Date.now() >= pair.expires) throw new Error('Expired QR')
  const response = await exchange(pair.slot, signal)
  if (response.status === 204) return null
  const body = new Uint8Array(await response.arrayBuffer())
  if (body.length !== 540) throw new Error('Invalid envelope')
  const clear = await crypto.subtle.decrypt(
    { name: 'AES-GCM', iv: body.slice(0, 12), additionalData: pair.slot },
    pair.key,
    body.slice(12),
  )
  const { server, grant } = JSON.parse(new TextDecoder().decode(clear))
  if (!/^[\w-]{43}$/.test(grant) || Date.now() >= pair.expires) throw new Error('Invalid grant')
  return { server: pairingServer(server), grant, verifier: pair.verifier }
}
