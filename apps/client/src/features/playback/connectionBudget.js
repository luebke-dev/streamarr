// Estimate from responses already received from this server. Ignore cached, tiny
// or incomplete transfers. No extra download or delay on the first play.
export function connectionBudget(server, timing = globalThis.performance) {
  if (!server || !timing?.getEntriesByType || !timing.now) return
  const root = server.replace(/\/+$/, '') + '/'
  const cutoff = timing.now() - 120000
  const rates = []
  const entries = timing.getEntriesByType('resource')
  for (let i = entries.length - 1; i >= 0 && rates.length < 7; i--) {
    const e = entries[i]
    if (e.responseEnd < cutoff || e.responseStatus >= 300) continue
    // A revalidated cached response may have a full body size but no transfer.
    if (!(e.transferSize >= 128 * 1024 && e.encodedBodySize >= 128 * 1024)) continue
    if (!e.responseStart || e.responseEnd <= e.responseStart || !e.name.startsWith(root)) continue
    const path = e.name.slice(root.length).split('?', 1)[0]
    if (!path.startsWith('api/stream/') && !path.startsWith('assets/')) continue
    const elapsed = Math.max(1, e.responseEnd - e.responseStart)
    rates.push((e.encodedBodySize * 8000) / elapsed)
  }
  if (rates.length < 3) return
  rates.sort((a, b) => a - b)
  // End-to-end headroom is about 28% including the API's 10% reserve.
  const budget = Math.round(rates[Math.floor(rates.length / 2)] * 0.8)
  if (budget >= 512000) return Math.min(1_000_000_000, budget)
}
