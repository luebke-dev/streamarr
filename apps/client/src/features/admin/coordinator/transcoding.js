export const sizes = {
  '480p': '480p',
  '720p': '720p',
  '1080p': '1080p',
  '1440p': '1440p',
  '4k': '2160p (4K)',
}

export const codecs = {
  allowed_video_codecs: { h264: 'H.264', h265: 'H.265', av1: 'AV1', vp9: 'VP9' },
  allowed_audio_codecs: { aac: 'AAC', opus: 'Opus', mp3: 'MP3' },
}

export const tuning = {
  thread_count: { min: 0, max: 128 },
  default_crf: { min: 0, max: 51 },
  hls_segment_duration: { min: 2, max: 60 },
}

const fields = ['max_resolution', ...Object.keys(codecs), ...Object.keys(tuning), 'ffmpeg_image']

// Never snapshot defaults into a host. Absent overrides follow future edits.
export function hostTranscoding(values = {}) {
  const result = {}
  for (const key of fields) {
    const value = values[key]
    if (value != null && value !== '') {
      result[key] = Array.isArray(value) ? [...value] : value
    }
  }
  return result
}

export function validField(key, value, local) {
  const { min, max } = tuning[key]
  return (local && value == null) || (Number.isInteger(value) && value >= min && value <= max)
}

export function validTuning(values, local) {
  return Object.keys(tuning).every((key) => validField(key, values[key], local))
}

export function effectiveCodecs(key, values, defaults) {
  const allowed = defaults?.[key]
  const picked = values?.[key]
  return Object.keys(codecs[key]).filter(
    (codec) =>
      (!allowed?.length || allowed.includes(codec)) && (!picked?.length || picked.includes(codec)),
  )
}

export function formatSummary(values, defaults, none) {
  const labels = Object.keys(sizes)
  const limits = [values?.max_resolution, defaults?.max_resolution].filter(
    (value) => value in sizes,
  )
  const size = limits.sort((a, b) => labels.indexOf(a) - labels.indexOf(b))[0]
  return [
    sizes[size],
    ...Object.keys(codecs).map(
      (key) =>
        effectiveCodecs(key, values, defaults)
          .map((name) => codecs[key][name])
          .join(', ') || none,
    ),
  ]
    .filter(Boolean)
    .join(' · ')
}
