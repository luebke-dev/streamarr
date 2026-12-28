// AVC decoder configuration is present at every random access point.
// It includes the actual profile, constraint flags and level from the encoder.
function codecFromConfig(config) {
  return (
    'avc1.' + Array.from(config.subarray(1, 4), (n) => n.toString(16).padStart(2, '0')).join('')
  )
}

export function previewVideoAvailable() {
  return typeof window.VideoDecoder === 'function' && typeof window.EncodedVideoChunk === 'function'
}

export function createPreviewDecoder(draw, fallback) {
  let decoder, painting, pending, timeout, config
  let closed = false
  let nextKey = true

  function fail() {
    if (closed) return
    close()
    fallback()
  }

  function paint() {
    painting = null
    const image = pending
    pending = null
    try {
      draw(image)
      clearTimeout(timeout)
    } catch {
      fail()
    } finally {
      image.close()
    }
  }

  function output(image) {
    if (closed) return image.close()
    pending?.close()
    pending = image
    painting ??= requestAnimationFrame(paint)
  }

  function close() {
    if (closed) return
    closed = true
    clearTimeout(timeout)
    if (painting != null) cancelAnimationFrame(painting)
    pending?.close()
    pending = null
    if (decoder && decoder.state !== 'closed') decoder.close()
  }

  function push(packet) {
    if (closed) return
    try {
      const length = (packet[0] << 8) | packet[1]
      if (
        packet.length <= length + 2 ||
        (length && (length < 7 || length > 4096 || packet[2] !== 1))
      )
        return fail()
      const key = length > 0
      if (decoder?.decodeQueueSize > 3) {
        decoder.reset()
        nextKey = true
        config = null
      }
      if (!key && nextKey) return
      const data = packet.subarray(length + 2)
      if (key) {
        const description = packet.subarray(2, length + 2)
        if (config?.length !== length || description.some((byte, i) => config[i] !== byte)) {
          decoder ??= new VideoDecoder({ output, error: fail })
          decoder.configure({
            codec: codecFromConfig(description),
            description,
            optimizeForLatency: true,
          })
          config = description.slice()
          clearTimeout(timeout)
          timeout = setTimeout(fail, 2500)
        }
        nextKey = false
      }
      decoder.decode(
        new EncodedVideoChunk({
          data,
          type: key ? 'key' : 'delta',
          timestamp: Math.round(performance.now() * 1000),
        }),
      )
    } catch {
      fail()
    }
  }

  return { push, close }
}
