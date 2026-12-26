import { isSquarePoster } from 'src/shared/composables/useMediaFormatters'

// Pack in catalogue order. Using the same tracks for layout and virtual
// scrolling avoids losing a tile where a wide cover pushes it to the next row.
export function posterRows(items, cardType, metrics) {
  if (!metrics) return []
  const { width, height, gap } = metrics
  const portrait = (height * 2) / 3
  const rows = []
  let row
  let used = 0
  for (const [index, item] of items.entries()) {
    const square = isSquarePoster(cardType(item))
    const size = square ? height : portrait
    // CSS can round fractional pixels when resolving the grid tracks.
    if (!row || used + gap + size > width + 0.1) {
      row = { start: index, tracks: [], center: square && height + gap + portrait > width + 0.1 }
      rows.push(row)
      used = 0
    }
    if (row.tracks.length) used += gap
    row.tracks.push(size + 'px')
    used += size
  }
  return rows
}
