// Every manually configured server, including QR and persisted native profiles.
export function isServerAddress(value, { requireHttps = true } = {}) {
  if (typeof value !== 'string' || /[\\\s?#]/.test(value)) return false
  try {
    const url = new URL(value)
    return (
      /^https?:\/\//.test(value) &&
      !url.username &&
      !url.password &&
      (!requireHttps || url.protocol === 'https:')
    )
  } catch {
    return false
  }
}
