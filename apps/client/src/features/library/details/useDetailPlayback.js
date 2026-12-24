import { computed, ref, watch } from 'vue'
import { loadMediaItem } from 'src/features/library/mediaService'

export function useDetailPlayback({
  mediaItem,
  isShow,
  isSeason,
  children,
  availability,
  playbackData,
  files,
  playQuery,
}) {
  // Use the very same target as the play button, including server-side resume decisions.
  const target = ref(null)
  const targetId = computed(
    () => (isShow.value || isSeason.value) && availability.value?.target_guid,
  )
  watch(
    [() => mediaItem.value?.guid, targetId],
    async ([id, guid], _, cleanup) => {
      target.value = null
      if (!id || !guid || id === guid) return
      let stale = false
      cleanup(() => {
        stale = true
      })
      try {
        const item = await loadMediaItem(guid, {
          load_files: true,
          load_releases: false,
          load_external_ids: false,
        })
        if (!stale && item?.guid === guid) target.value = item
      } catch {
        // Playback can still start from the availability response.
      }
    },
    { immediate: true },
  )
  const episode = computed(
    () => target.value || (isSeason.value && children.value.find((e) => e.guid === targetId.value)),
  )
  const seasonGuid = computed(() => episode.value?.parent_guid)
  const episodeCode = computed(() => {
    const season = isSeason.value
      ? mediaItem.value
      : children.value.find((s) => s.guid === seasonGuid.value)
    const sn = season?.sequence_number ?? episode.value?.season_number
    const en = episode.value?.sequence_number ?? episode.value?.episode_number
    return sn != null && en != null ? 'S' + sn + ' E' + en : ''
  })
  const progress = computed(() => {
    const container = isShow.value || isSeason.value
    const data = playbackData.value
    const item = container ? episode.value : mediaItem.value
    const list = container ? item?.files : files.value
    const file = list?.find((f) => f.guid === playQuery.value.media_source_id) ?? list?.[0]
    const duration = file?.duration || (!container && data.duration_seconds) || item?.runtime * 60
    const seconds = container
      ? availability.value?.progress_seconds
      : !data.is_played && data.playback_position_seconds
    if (!(seconds > 0) || (duration && seconds >= duration)) return null
    return {
      ratio: duration ? seconds / duration : null,
      minutes: duration ? Math.ceil((duration - seconds) / 60) : null,
    }
  })
  return { episode, seasonGuid, episodeCode, progress }
}
