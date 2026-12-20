// Fixed-layout books share the same one-page-at-a-time reader on every platform.
const maxPageBytes = 32 * 1024 * 1024
const maxArchiveBytes = 192 * 1024 * 1024

export function orderedPages(entries) {
  return entries
    .filter(
      ({ name }) => !/(^|\/)\.|^__MACOSX\//.test(name) && /\.(?:png|webp|jpe?g|avif)$/i.test(name),
    )
    .sort((a, b) => a.name.localeCompare(b.name, 'en', { numeric: true }))
}

async function archiveBytes(url, signal) {
  const response = await fetch(url, { signal })
  if (!response.ok || Number(response.headers.get('content-length')) > maxArchiveBytes)
    throw new Error('Invalid archive')
  const reader = response.body.getReader()
  const parts = []
  let size = 0
  while (true) {
    const { value, done } = await reader.read()
    if (done) break
    size += value.byteLength
    if (size > maxArchiveBytes) {
      await reader.cancel()
      throw new Error('Archive too large')
    }
    parts.push(value)
  }
  return new Blob(parts).arrayBuffer()
}

async function comicPages(format, url, signal) {
  const data = await archiveBytes(url, signal)
  if (format === 'cbz') {
    const { default: zip } = await import('jszip')
    const archive = await zip.loadAsync(data)
    const pages = orderedPages(Object.values(archive.files).filter((file) => !file.dir))
    return {
      pages,
      async read(file) {
        if (file._data?.uncompressedSize > maxPageBytes) throw new Error('Page too large')
        return file.async('uint8array')
      },
    }
  }
  signal.throwIfAborted()
  const worker = new Worker(new URL('./comicRar.worker.js', import.meta.url), { type: 'module' })
  signal.addEventListener('abort', () => worker.terminate(), { once: true })
  const request = (message) =>
    new Promise((resolve, reject) => {
      signal.throwIfAborted()
      const abort = () => reject(signal.reason)
      signal.addEventListener('abort', abort, { once: true })
      worker.onmessage = ({ data }) => {
        signal.removeEventListener('abort', abort)
        if (data) resolve(data)
        else reject(new Error('Invalid RAR archive'))
      }
      worker.onerror = () => {
        signal.removeEventListener('abort', abort)
        reject(new Error('RAR worker unavailable'))
      }
      worker.postMessage(message, message instanceof ArrayBuffer ? [message] : [])
    })
  const pages = orderedPages(await request(data))
  return {
    pages,
    read(file) {
      if (file.unpSize > maxPageBytes || file.flags.encrypted)
        throw new Error('Unsupported RAR page')
      return request(file.name)
    },
  }
}

export async function openPages(format, url, signal) {
  if (format === 'pdf') {
    const [pdf, { default: worker }] = await Promise.all([
      import('pdfjs-dist/legacy/build/pdf.mjs'),
      import('pdfjs-dist/legacy/build/pdf.worker.min.mjs?worker&url'),
    ])
    pdf.GlobalWorkerOptions.workerSrc = worker
    signal.throwIfAborted()
    const task = pdf.getDocument({ url, isEvalSupported: false, useWasm: false, enableXfa: false })
    signal.addEventListener('abort', () => task.destroy(), { once: true })
    const doc = await task.promise
    return {
      count: doc.numPages,
      async render(index, canvas) {
        const page = await doc.getPage(index + 1)
        const { width, height } = page.getViewport({ scale: 1 })
        const viewport = page.getViewport({
          scale: Math.min(
            3000 / Math.max(width, height),
            Math.max(1, (window.innerWidth * devicePixelRatio) / width),
          ),
        })
        canvas.width = viewport.width
        canvas.height = viewport.height
        try {
          await page.render({ canvasContext: canvas.getContext('2d'), viewport }).promise
        } finally {
          page.cleanup()
        }
      },
    }
  }
  const { pages, read } = await comicPages(format, url, signal)
  if (!pages.length) throw new Error('No comic pages')
  return {
    count: pages.length,
    async render(index, canvas) {
      const bytes = await read(pages[index])
      if (bytes.length > maxPageBytes) throw new Error('Page too large')
      const bitmap = await createImageBitmap(new Blob([bytes]))
      try {
        const scale = Math.min(1, 3000 / Math.max(bitmap.width, bitmap.height))
        canvas.width = bitmap.width * scale
        canvas.height = bitmap.height * scale
        canvas.getContext('2d').drawImage(bitmap, 0, 0, canvas.width, canvas.height)
      } finally {
        bitmap.close()
      }
    },
  }
}
