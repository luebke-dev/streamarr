import { formatFileSize, formatSpeed } from 'src/shared/composables/useMediaFormatters'

export function isStale(snapshot) {
  const last = snapshot?.history?.at(-1)
  if (!last) return false
  const age = snapshot.at - last.at
  return !Number.isFinite(age) || age < 0 || age > snapshot.interval * 3
}

function percentage(used, total) {
  return Number.isFinite(used) && total > 0 ? (used / total) * 100 : null
}

function nodes(point) {
  // Flat GPU samples from an older API have no reliable owner.
  const hosts =
    point.hosts ??
    (point.gpus?.length
      ? [{ id: 'legacy', name: 'Coordinator', status: 'gpu_only', gpus: point.gpus }]
      : [])
  const api = { ...point, id: 'api', name: 'Streamarr API', status: 'ok', gpus: [] }
  return new Map([api, ...hosts].map((host) => [host.id, host]))
}

const size = (n) => formatFileSize(n, { maxDecimals: 1 })
const percent = (n) => Math.round(n) + ' %'
const speed = (n) => (n === 0 ? '0 B/s' : formatSpeed(n))

// Use the same labels, units and missing-value handling on the dashboard
// and in the history. Match a device only within its own runner.
export function resourceGroups(history, tr) {
  if (!history.length) return []
  const samples = history.map(nodes)
  return [...samples.at(-1).values()].map((host) => {
    const points = samples.map((sample) => sample.get(host.id))
    function metric(key, title, values, format, color, rate = false) {
      const current = values.at(-1)
      const known = Number.isFinite(current)
      return {
        key,
        title,
        color,
        values,
        rate,
        value: known ? format(current) : '–',
        ratio: known && !rate ? Math.min(1, Math.max(0, current / 100)) : null,
      }
    }
    const metrics = points.some((point) => point?.status === 'ok')
      ? [
          metric(
            'cpu',
            'CPU',
            points.map((p) => p?.cpu),
            percent,
            '#71baff',
          ),
          metric(
            'ram',
            'RAM',
            points.map((p) => percentage(p?.ram_used, p?.ram_total)),
            () => size(host.ram_used) + ' / ' + size(host.ram_total),
            '#b097ff',
          ),
          ...['rx_bps', 'tx_bps'].map((key) =>
            metric(
              key,
              tr(key),
              points.map((p) => p?.[key]),
              speed,
              '#79c9ec',
              true,
            ),
          ),
        ]
      : []
    // Keep the historical curves while a runner is down, with a gap at the
    // missing sample. The dashboard passes only the latest point.
    const inventory = [...points].reverse().find((point) => point && point.status !== 'unavailable')
    const devices = (inventory?.gpus || []).map((gpu, index, cards) => {
      const duplicate = cards.some((other) => other !== gpu && other.name === gpu.name)
      const id = gpu.id ?? gpu.name + ':' + index
      const name = duplicate ? gpu.name + ' · ' + (gpu.id?.slice(0, 6) ?? index + 1) : gpu.name
      const readings = points.map((sample) => {
        if (gpu.id) return sample?.gpus?.find((card) => card.id === gpu.id)
        if (sample === inventory) return gpu
        // Never splice two identically named GPUs together on an older runner.
        const matches = sample?.gpus?.filter((card) => !card.id && card.name === gpu.name)
        return !duplicate && matches?.length === 1 ? matches[0] : null
      })
      return {
        id,
        name,
        metrics: [
          metric(
            'gpu:' + id,
            'GPU',
            readings.map((g) => g?.busy),
            percent,
            '#56e0bc',
          ),
          metric(
            'vram:' + id,
            'VRAM',
            readings.map((g) => percentage(g?.used, g?.total)),
            () => size(gpu.used) + ' / ' + size(gpu.total),
            '#fbb46c',
          ),
        ],
      }
    })
    const rows = metrics.length ? [{ id: 'system', metrics }, ...devices] : devices
    return {
      id: host.id,
      name: host.name,
      status: host.status,
      icon: host.id === 'api' ? 'mdi-server-outline' : 'mdi-server-network',
      statusLabel: tr(
        host.status === 'unavailable' ? 'noSample' : host.status === 'gpu_only' ? 'gpuOnly' : 'ok',
      ),
      rows,
    }
  })
}
