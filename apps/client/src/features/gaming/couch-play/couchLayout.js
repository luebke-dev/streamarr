// The WebView and the native render surface use the same normalized rectangles.
export function screenLayout(count, mode, width, height) {
  if (count === 1) return [[0, 0, 1, 1]]
  if (![2, 3, 4].includes(count)) return []
  if (mode === 'auto') mode = count > 2 ? 'grid' : width > height ? 'horizontal' : 'vertical'
  const columns = mode === 'horizontal' ? count : mode === 'vertical' ? 1 : 2
  const rows = Math.ceil(count / columns)
  return Array.from({ length: count }, (_, index) => {
    const row = Math.floor(index / columns)
    const unused = Math.max(0, (row + 1) * columns - count)
    return [((index % columns) + unused / 2) / columns, row / rows, 1 / columns, 1 / rows]
  })
}

// Calculate each output independently. A portrait screen can stack its
// two games while the other monitor keeps its two games side by side.
export function screenTiles(monitors, mode, width, height, outputs = []) {
  const tiles = Array(monitors.length)
  for (const id of new Set(monitors)) {
    const indices = monitors.flatMap((m, i) => (m === id ? [i] : []))
    const output = id && outputs.find((screen) => screen.id === id)
    const group = screenLayout(
      indices.length,
      mode,
      output?.width || width,
      output?.height || height,
    )
    indices.forEach((seat, i) => {
      tiles[seat] = group[i]
    })
  }
  return tiles
}

export function assignSeat(routing, physical, seat) {
  const other = routing.indexOf(seat)
  if (other < 0 || !Number.isInteger(physical) || physical < 0 || physical >= routing.length)
    return routing
  const next = routing.slice()
  next[other] = routing[physical]
  next[physical] = seat
  return next
}
