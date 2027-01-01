// Video.js creates a new VHS transport on every source change. Install the
// per-player hook before its first request, including for very fast local servers.
export function bindHlsAuth(player, source) {
  let xhr
  let disposed = false
  let authorize
  function detach() {
    xhr?.offRequest(authorize)
    xhr = null
  }
  function bind() {
    if (disposed) return
    const next = player.tech?.({ IWillNotUseThisInPlugins: true })?.vhs?.xhr
    if (!next?.onRequest || next === xhr) return
    detach()
    const stream = source()
    if (!stream?.token || !stream.url) return
    const playlist = new URL(stream.url, window.location.href)
    const directory = new URL('.', playlist).href
    const token = stream.token
    authorize = (options) => {
      // Only requests under this server's session directory carry its play token.
      if (options.uri && new URL(options.uri, playlist).href.startsWith(directory)) {
        options.headers = { ...options.headers, Authorization: `Bearer ${token}` }
      }
      return options
    }
    xhr = next
    xhr.onRequest(authorize)
  }
  // The ready event fires inside the tech constructor. It only becomes
  // accessible through player.tech() after that synchronous call returns.
  player.on('xhr-hooks-ready', () => queueMicrotask(bind))
  player.on('dispose', () => {
    disposed = true
    detach()
  })
  bind()
}
