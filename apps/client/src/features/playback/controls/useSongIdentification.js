import { ref, watch } from 'vue'
import { api } from 'src/shared/api/client'
import { logger } from 'src/shared/utils/logger'

export function useSongIdentification({ uuid, position, t }) {
  const identifyingSong = ref(false)
  const identifiedSong = ref(null)
  const showSongDialog = ref(false)
  const songError = ref(null)

  // A slow recognition request must never pop up over the next episode.
  let generation = 0
  watch(
    uuid,
    () => {
      generation++
      identifyingSong.value = false
      showSongDialog.value = false
      identifiedSong.value = null
      songError.value = null
    },
    { flush: 'sync' },
  )

  async function handleIdentifySong() {
    if (!uuid.value || identifyingSong.value) return
    const request = generation
    identifyingSong.value = true
    identifiedSong.value = null
    songError.value = null
    try {
      const response = await api.post(`/api/play/${uuid.value}/identify-song`, null, {
        params: { position: position() },
      })
      if (request !== generation) return
      if (response.data.status === 'identified') identifiedSong.value = response.data.song
    } catch (error) {
      if (request !== generation) return
      logger.error('Failed to identify song:', error)
      const detail = error.response?.data?.detail
      songError.value = typeof detail === 'string' ? detail : t('player.identifyError')
    } finally {
      if (request === generation) {
        identifyingSong.value = false
        showSongDialog.value = true
      }
    }
  }

  return { identifyingSong, identifiedSong, showSongDialog, songError, handleIdentifySong }
}
