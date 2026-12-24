import { ref, onBeforeUnmount } from 'vue'
import { getServerUrl } from 'src/platform/authStorage'

export function useBookPlayback({ status, loading }) {
  const bookFileUrl = ref('')
  const bookFormat = ref('')
  const bookFileName = ref('')

  let objectUrl
  function release() {
    if (objectUrl) URL.revokeObjectURL(objectUrl)
    objectUrl = null
  }
  onBeforeUnmount(release)

  function openBookFile(playResponse, localUrl) {
    release()
    if (localUrl?.startsWith('blob:')) objectUrl = localUrl
    const baseUrl = getServerUrl(window.location.origin)
    bookFileUrl.value =
      localUrl || `${baseUrl}/api/stream/book/file?token=${encodeURIComponent(playResponse.token)}`
    bookFormat.value = playResponse.book_format || ''
    bookFileName.value = playResponse.file_name || ''
    status.value = 'book-reading'
    loading.value = false
  }

  return {
    bookFileUrl,
    bookFormat,
    bookFileName,
    openBookFile,
  }
}
