// The streams API selects a source file. A single Video.js rendition can instead
// be a smaller server encode, including one with the same size as another file.
export function browserQuality(options, info, sourceId) {
  const file = info?.source_file?.file_guid || sourceId
  const source = options.find((o) => (file ? o.file_guid === file : o.is_current))
  const output = info?.transcoding
  const height = outputHeight(output?.resolution)
  const levels = options.map((option) => {
    if (!output?.max_height || option.height <= output.max_height) return option
    return { ...option, is_available: false, sourceOnly: option === source }
  })
  let index = options.indexOf(source)
  if (height && source && height !== source.height) {
    index = levels.findIndex((o) => o.source === 'transcode' && o.height === height)
    if (index < 0) {
      // A local file or a non-standard output can suppress this preset in /streams.
      index = levels.findIndex((o) => o.height <= height)
      if (index < 0) index = levels.length
      levels.splice(index, 0, {
        label: height === 2160 ? '4K' : height + 'p',
        height,
        source: 'transcode',
      })
    }
  }
  return { levels, index }
}

function outputHeight(resolution) {
  if (typeof resolution !== 'string') return null
  if (resolution.toLowerCase() === '4k') return 2160
  return Number(/^(?:\d+[x×:])?(\d+)p?$/.exec(resolution)?.[1]) || null
}
