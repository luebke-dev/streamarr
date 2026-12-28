import { ref, watch } from 'vue'
import { takeReadingApproval } from 'src/features/playback/approval'
import { acquisitionRequest } from 'src/features/acquisition/useAcquisition'

// A loaded book counts while the reader is visible. Use the existing device
// heartbeat, including its pause and disconnect handling. Keep the exact CFI
// in the book's own progress, never in the public player position.
export function useReadingPresence({ wsStore, status, uuid, contentInfo, goBack, localOnly }) {
  const opened = ref(null)
  watch([opened, uuid, status], ([id, current, page], _, onCleanup) => {
    if (!id || id !== current || page !== 'book-reading') {
      opened.value = null
      return
    }
    const grant = takeReadingApproval(id)
    const update = () =>
      wsStore.updatePlaybackStatus({
        mediaGuid: id,
        mediaType: 'book',
        mediaTitle: contentInfo.value?.title,
        isPlaying: !document.hidden,
      })
    update()
    document.addEventListener('visibilitychange', update)
    const off = wsStore.on('remote_control', ({ command, payload }) => {
      if (command === 'stop' && payload?.expected_media_guid === id) goBack()
    })
    onCleanup(() => {
      off()
      document.removeEventListener('visibilitychange', update)
      if (wsStore.currentPlayback.value?.mediaGuid === id) wsStore.clearPlaybackStatus()
      if (grant)
        void acquisitionRequest('access/' + grant + '/finish', { method: 'post' }).catch(() => {})
    })
  })
  return () => {
    if (!localOnly()) opened.value = uuid.value
  }
}
