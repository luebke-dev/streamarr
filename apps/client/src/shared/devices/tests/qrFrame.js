import QRCode from 'qrcode'

// A QR image with a four-module quiet zone, in the same RGBA format as ImageData.
export function qrFrame(value) {
  const image = QRCode.create(value).modules
  const size = (image.size + 8) * 5
  const pixels = new Uint8ClampedArray(size * size * 4).fill(255)
  for (let y = 0; y < image.size; y++)
    for (let x = 0; x < image.size; x++)
      if (image.get(y, x)) {
        for (let dy = 0; dy < 5; dy++)
          for (let dx = 0; dx < 5; dx++) {
            const offset = 4 * ((20 + y * 5 + dy) * size + 20 + x * 5 + dx)
            pixels.fill(0, offset, offset + 3)
          }
      }
  return { pixels, size }
}
