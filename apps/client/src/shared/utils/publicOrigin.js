// Both first-run and the admin form store an origin, without credentials or a path.
export function publicOrigin(value) {
  try {
    const url = new URL(value)
    if (
      !['http:', 'https:'].includes(url.protocol) ||
      url.username ||
      url.password ||
      url.pathname !== '/' ||
      url.search ||
      url.hash
    )
      return ''
    return url.origin
  } catch {
    return ''
  }
}
