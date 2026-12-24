/** Expand repeated LRC timestamps and group simultaneous lines, e.g. translations. */
export function timedLyrics(text) {
  if (typeof text !== 'string') return []
  const offset = Number(text.match(/^\s*\[offset:\s*([+-]?\d+)\]\s*$/im)?.[1] || 0)
  const rows = new Map()
  for (const raw of text.split(/\r?\n/)) {
    const stamps = [...raw.matchAll(/\[(\d{1,4}):([0-5]\d)(?:[.:](\d{1,3}))?\]/g)]
    if (!stamps.length) continue
    const line = raw.slice(stamps.at(-1).index + stamps.at(-1)[0].length).trim()
    if (!line) continue
    for (const [, minutes, seconds, fraction = ''] of stamps) {
      const ms = Math.max(0, (+minutes * 60 + +seconds) * 1000 + +fraction.padEnd(3, '0') - offset)
      if (!rows.has(ms)) rows.set(ms, new Set())
      rows.get(ms).add(line)
    }
  }
  return [...rows]
    .sort(([a], [b]) => a - b)
    .map(([time, lines]) => ({ time: time / 1000, text: [...lines].join('\n') }))
}

export function currentLine(lines, seconds) {
  let left = 0
  let right = lines.length
  while (left < right) {
    const mid = Math.floor((left + right) / 2)
    if (lines[mid].time > seconds) right = mid
    else left = mid + 1
  }
  return left - 1
}
