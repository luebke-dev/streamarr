import { onBeforeUnmount } from 'vue'

export function stopCapture(stream) {
  stream?.getTracks().forEach((track) => track.stop())
}

// Android may enter picture-in-picture while the WebView still reports visible.
// Stop even pending requests. Only a new user action may start capture again.
export function useMediaCapture(stop) {
  function hidden() {
    if (document.hidden) stop()
  }
  document.addEventListener('visibilitychange', hidden)
  window.addEventListener('pagehide', stop)
  window.addEventListener('streamarr-stop-capture', stop)
  onBeforeUnmount(() => {
    document.removeEventListener('visibilitychange', hidden)
    window.removeEventListener('pagehide', stop)
    window.removeEventListener('streamarr-stop-capture', stop)
    stop()
  })

  return (constraints) => {
    if (document.hidden) throw new DOMException('The page is not visible', 'AbortError')
    return navigator.mediaDevices.getUserMedia(constraints)
  }
}
