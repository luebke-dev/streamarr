// The web client can consume the first catalog matches before the slowest
// provider finishes. Ordinary JSON (e.g. age-restricted searches) stays valid.
const contentType = 'application/x-ndjson'

export function streamOptions(onPreview) {
  if (!onPreview || !globalThis.Response?.prototype || !('body' in Response.prototype)) return {}
  return {
    adapter: 'fetch',
    responseType: 'stream',
    headers: { Accept: contentType + ', application/json' },
  }
}

export async function readSearchResponse({ data, headers }, onPreview, signal) {
  if (!data?.getReader) return data
  if (!headers?.['content-type']?.startsWith(contentType)) return new Response(data).json()

  const reader = data.getReader()
  const decoder = new TextDecoder()
  const cancel = () => reader.cancel().catch(() => {})
  signal.addEventListener('abort', cancel, { once: true })
  let pending = ''
  try {
    while (!signal.aborted) {
      const { value, done } = await reader.read()
      if (signal.aborted) return
      pending += decoder.decode(value, { stream: !done })
      const lines = pending.split('\n')
      pending = done ? '' : lines.pop()
      for (const line of lines) {
        if (!line.trim()) continue
        const { preview, result, error } = JSON.parse(line)
        if (error) throw new Error('Search failed')
        if (result) return result
        if (preview?.hits?.length) onPreview(preview)
      }
      if (done) throw new Error('Incomplete search response')
    }
  } finally {
    signal.removeEventListener('abort', cancel)
    await cancel()
  }
}
