import { createExtractorFromData } from 'node-unrar-js/esm/index.esm.js'
import wasm from 'node-unrar-js/esm/js/unrar.wasm?url'

// One worker per open archive. No filesystem extraction, only the requested image.
let extractor
self.onmessage = async ({ data }) => {
  try {
    if (data instanceof ArrayBuffer) {
      const wasmBinary = await (await fetch(wasm)).arrayBuffer()
      extractor = await createExtractorFromData({ data, wasmBinary })
      const headers = [...extractor.getFileList().fileHeaders]
      self.postMessage(headers.filter((file) => !file.flags.directory))
    } else {
      const [entry] = [...extractor.extract({ files: [data] }).files]
      self.postMessage(entry.extraction)
    }
  } catch {
    self.postMessage(null)
  }
}
