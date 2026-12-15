/**
 * Background style that crops the hovered frame out of its sprite sheet.
 *
 * The frames sit in a `columns × rows` grid per sheet, one frame every
 * `interval_seconds`, so the hovered time picks a sheet and a cell inside it.
 */
export function trickplayCell(manifest, time) {
  if (time === null || !manifest?.ready || !manifest.sprites?.length) return null

  const interval = manifest.interval_seconds || 10
  const columns = manifest.columns || 10
  const rows = manifest.rows || 10
  const width = manifest.thumbnail_width || 160
  const height = manifest.thumbnail_height || 90
  const perSheet = columns * rows

  const frame = Math.floor(Math.max(0, time) / interval)
  const sheet = manifest.sprites[Math.floor(frame / perSheet)]
  if (!sheet?.url) return null

  const cell = frame % perSheet
  const column = cell % columns
  const row = Math.floor(cell / columns)

  return {
    width: `${width}px`,
    height: `${height}px`,
    url: sheet.url,
    backgroundPosition: `-${column * width}px -${row * height}px`,
    backgroundSize: `${columns * width}px ${rows * height}px`,
  }
}

export function trickplayFrame(manifest, time) {
  const cell = trickplayCell(manifest, time)
  if (!cell) return null
  const { url, ...style } = cell
  return { ...style, backgroundImage: `url(${url})` }
}
