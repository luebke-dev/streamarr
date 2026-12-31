import { computed, reactive, watch } from 'vue'
import { trickplayCell } from './trickplayFrame'

export function useTrickplayThumbnail(props, hoverTime) {
  // CSS background requests bypass the desktop network bridge. Use the same
  // pinned transport as playback and retain only the last few hovered sheets.
  const cell = computed(() => trickplayCell(props.trickplay, hoverTime.value))
  const sheetUrl = computed(() => cell.value?.url)
  const sheets = reactive(new Map())
  watch(
    () => props.itemGuid,
    () => sheets.clear(),
  )
  watch(sheetUrl, async (url, _, cleanup) => {
    if (!props.trickplay?.viaShell || !url || sheets.has(url)) return
    const controller = new AbortController()
    cleanup(() => controller.abort())
    try {
      const response = await fetch(url, { signal: controller.signal })
      if (!response.ok || controller.signal.aborted) return
      const blob = await response.blob()
      if (blob.type !== 'image/webp' || controller.signal.aborted) return
      const reader = new FileReader()
      reader.onload = () => {
        if (controller.signal.aborted) return
        if (sheets.size >= 4) sheets.delete(sheets.keys().next().value)
        sheets.set(url, reader.result)
      }
      reader.readAsDataURL(blob)
    } catch {
      // The time and chapter label stay usable while the sheet is unavailable.
    }
  })
  return computed(() => {
    if (!cell.value) return null
    const { url, ...style } = cell.value
    const image = props.trickplay?.viaShell ? sheets.get(url) : url
    return image ? { ...style, backgroundImage: `url(${image})` } : null
  })
}
