import { computed, ref, watch } from 'vue'
import { usePosterSource } from 'src/features/library/artwork/usePosterSource'

// Keep the two image readers mounted when the preview becomes the current
// cover. In particular, do not revoke and refetch an authenticated blob.
export function useTrackCovers(local, track, deviceKey) {
  const active = computed(() => (local.currentTrack || local.requestedTrack)?.albumArt)
  const neighbor = ref(null)
  const previewSource = computed(() => neighbor.value?.albumArt)
  const sources = [ref(null), ref(null)]
  const images = sources.map((source) => usePosterSource(source))
  const front = ref(0)
  watch(
    [active, previewSource],
    ([current, next]) => {
      if (current && sources[1 - front.value].value === current) front.value = 1 - front.value
      sources[front.value].value = current
      sources[1 - front.value].value = next === current ? null : next
    },
    { immediate: true },
  )

  const localArtwork = computed(() => images[front.value].value)
  const extra = usePosterSource(() =>
    deviceKey.value || !active.value ? track.value?.albumArt : null,
  )
  const artwork = computed(() =>
    deviceKey.value ? extra.value : localArtwork.value || extra.value,
  )
  const preview = computed(() => {
    if (!neighbor.value || deviceKey.value) return null
    return {
      track: neighbor.value,
      artwork: previewSource.value === active.value ? artwork.value : images[1 - front.value].value,
    }
  })

  function previewStep(step) {
    // Use the queue panel's order. A remote receiver and a new shuffle
    // cycle cannot predict their next song without actually advancing.
    if (!step || deviceKey.value || !local.queue.length) {
      neighbor.value = null
      return
    }
    const order = local.playOrder
    const index = order.indexOf(local.queueIndex) + step
    const wrapped = (index + order.length) % order.length
    neighbor.value = local.queue[order[local.shuffle ? index : wrapped]] || null
  }

  return { artwork, localArtwork, preview, previewStep }
}
