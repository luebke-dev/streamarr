function parseAddress(value) {
  if (typeof value !== 'string' || /[\\\s?#]/.test(value) || !/^https?:\/\/[^/]/i.test(value))
    return null
  try {
    const url = new URL(value)
    return url.username || url.password ? null : url
  } catch {
    return null
  }
}

// QR links and native server profiles may include a base path.
export function isServerAddress(value, { requireHttps = true } = {}) {
  const url = parseAddress(value)
  return !!url && (!requireHttps || url.protocol === 'https:')
}

// Invitations and sign-in links are built from an origin.
export function publicOrigin(value) {
  const url = parseAddress(value)
  return url && /^https?:\/\/[^/@]+\/?$/i.test(value) ? url.origin : ''
}
