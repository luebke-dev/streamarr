// Render the oriented image locally. The server receives only the square
// thumbnail, never the source file, its name or its camera metadata.
export async function profileThumbnail(file) {
  if (
    !['image/jpeg', 'image/webp', 'image/png'].includes(file.type) ||
    !file.size ||
    file.size > 10 * 1024 * 1024
  ) {
    throw new Error('Unsupported profile picture')
  }
  const url = URL.createObjectURL(file)
  try {
    const photo = new Image()
    photo.src = url
    await photo.decode()
    const { naturalWidth: width, naturalHeight: height } = photo
    const edge = Math.min(width, height)
    if (!edge || width * height > 50_000_000) throw new Error('Invalid dimensions')
    const canvas = document.createElement('canvas')
    canvas.width = canvas.height = 192
    const ctx = canvas.getContext('2d')
    ctx.imageSmoothingQuality = 'high'
    ctx.drawImage(photo, (width - edge) / 2, (height - edge) / 2, edge, edge, 0, 0, 192, 192)
    const data = canvas.toDataURL('image/png').split(',')[1]
    if (!data || data.length > 262144) throw new Error('Invalid thumbnail')
    return data
  } finally {
    URL.revokeObjectURL(url)
  }
}
