import { ref } from 'vue'
import { getMediaStreams } from 'src/features/playback/usePlay'
import { getCodecCapabilities } from 'src/platform/capabilities'
import { recoveryQuality, serverQualities } from 'src/features/playback/native/nativePlaybackExtras'
import { logger } from 'src/shared/utils/logger'

export function useNativeQuality({ currentItem, canRecover }) {
  let revision = 0
  const qualityChoices = ref([])
  const selectedQuality = ref(0)
  let sourceHeight = 0
  const adaptiveHeight = ref(0)
  function recoveryHeight() {
    if (!canRecover()) return null
    const level = recoveryQuality(
      qualityChoices.value,
      selectedQuality.value,
      adaptiveHeight.value || sourceHeight,
    )
    if (level) adaptiveHeight.value = level.height
    return level?.height
  }
  async function loadServerQualities() {
    const item = currentItem.value
    const generation = ++revision
    try {
      const [streams, capabilities] = await Promise.all([
        getMediaStreams(item),
        getCodecCapabilities(),
      ])
      if (item === currentItem.value && generation === revision) {
        sourceHeight =
          streams.quality_options?.find((o) => o.source === 'file' && o.is_current)?.height || 0
        qualityChoices.value = serverQualities(
          streams.quality_options || [],
          capabilities.max_resolution,
        )
      }
    } catch (error) {
      logger.debug('Quality options unavailable', error)
    }
  }

  function selectQuality(index) {
    adaptiveHeight.value = 0
    selectedQuality.value = index
  }
  function resetQuality() {
    revision++
    sourceHeight = 0
    selectQuality(0)
    qualityChoices.value = []
  }
  return {
    qualityChoices,
    selectedQuality,
    adaptiveHeight,
    selectQuality,
    resetQuality,
    recoveryHeight,
    loadServerQualities,
  }
}
