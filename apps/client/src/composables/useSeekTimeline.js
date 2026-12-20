import { computed, ref, watch } from 'vue'

export function seekRegions(markers, duration) {
  if (!markers || !Number.isFinite(duration) || duration <= 0) return []
  const regions = []
  for (const type of ['intro', 'outro', 'credits']) {
    const rows = Array.isArray(markers.markers)
      ? markers.markers.filter((row) => row?.marker_type === type)
      : []
    if (!rows.length) rows.push({ start: markers[type + '_start'], end: markers[type + '_end'] })
    for (const row of rows) {
      const start = row.start
      const end = row.end ?? (type === 'intro' ? null : duration)
      if (
        !Number.isFinite(start) ||
        !Number.isFinite(end) ||
        start >= duration ||
        end <= Math.max(0, start)
      )
        continue
      regions.push({ type, start: Math.max(0, start), end: Math.min(duration, end) })
    }
  }
  return regions
}

export function useSeekTimeline(props, duration, fallback = () => []) {
  const saved = ref([])
  watch(
    () => [props.itemGuid, props.offline],
    async ([id, offline], _, cleanup) => {
      saved.value = []
      if (!id || offline) return
      const controller = new AbortController()
      cleanup(() => controller.abort())
      try {
        const { api } = await import('src/boot/axios')
        const { data } = await api.get('/api/media/' + encodeURIComponent(id) + '/chapters', {
          signal: controller.signal,
        })
        if (!controller.signal.aborted && Array.isArray(data))
          saved.value = data.filter(
            (c) => Number.isFinite(c?.start_seconds) && c.start_seconds >= 0,
          )
      } catch {
        // The decoder may still expose embedded chapters.
      }
    },
    { immediate: true },
  )
  const chapters = computed(() => (saved.value.length ? saved.value : fallback()))
  const regions = computed(() => seekRegions(props.markers, duration()))
  const ticks = computed(() => [
    ...new Set(
      chapters.value.map((c) => c.start_seconds).filter((start) => start > 0 && start < duration()),
    ),
  ])
  function describe(time, t) {
    if (time == null) return ''
    const region = regions.value.find((r) => time >= r.start && time < r.end)
    const chapter = chapters.value.findLast(
      (c) => c.start_seconds <= time && (c.end_seconds == null || c.end_seconds > time),
    )
    return [
      ...new Set([region && t('markers.types.' + (region.type === 'outro' ? 'credits' : region.type)), chapter?.title].filter(Boolean)),
    ].join(' · ')
  }
  return { chapters, regions, ticks, describe }
}
