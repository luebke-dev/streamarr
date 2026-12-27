// Only return to the exact loopback callback shown before consent.
export function checkedCallback(value, expected) {
  if (!expected || typeof value !== 'string') return null
  let callback
  try {
    callback = new URL(value)
  } catch {
    return null
  }
  if (
    callback.protocol !== 'http:' ||
    !['127.0.0.1', '[::1]', 'localhost'].includes(callback.hostname) ||
    callback.username ||
    callback.password ||
    callback.hash ||
    value.split('?')[0] !== expected ||
    !/^http:\/\/(?:127\.0\.0\.1|\[::1\]|localhost):\d{1,5}(?:\/[a-zA-Z0-9._~/-]*)?$/.test(expected)
  )
    return null
  return callback.href
}

export function pairingCode(value) {
  const raw = value.trim().replace(/[-\s]/g, '').toUpperCase()
  return /^[A-Z2-9]{8}$/.test(raw) ? raw.slice(0, 4) + '-' + raw.slice(4) : null
}
