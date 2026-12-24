import { useI18n } from 'vue-i18n'
import { formatTime } from 'src/shared/composables/useMediaFormatters'

export function useDeviceFormatters() {
  const { t } = useI18n()
  function parseUtcDate(dateString) {
    if (!dateString) return null
    // Backend returns naive UTC timestamps without 'Z' — force UTC parsing
    const s = dateString.endsWith('Z') || dateString.includes('+') ? dateString : dateString + 'Z'
    return new Date(s)
  }

  function formatDate(dateString) {
    if (!dateString) return t('adminDevices.never')
    return parseUtcDate(dateString).toLocaleString()
  }

  function formatRelativeTime(dateString) {
    if (!dateString) return t('adminDevices.never')
    const date = parseUtcDate(dateString)
    const now = new Date()
    const diffMs = now - date
    const diffMins = Math.floor(diffMs / 60000)
    const diffHours = Math.floor(diffMs / 3600000)
    const diffDays = Math.floor(diffMs / 86400000)

    if (diffMins < 1) return t('adminDevices.justNow')
    if (diffMins < 60) return t('adminDevices.minutesAgo', { count: diffMins })
    if (diffHours < 24) return t('adminDevices.hoursAgo', { count: diffHours })
    if (diffDays < 7) return t('adminDevices.daysAgo', { count: diffDays })
    return date.toLocaleDateString()
  }

  function formatPlaybackTime(seconds) {
    // Guard non-positive values to '0:00' (matches prior behavior), then delegate
    // the h:mm:ss / m:ss breakdown to the canonical formatter. For seconds > 0 the
    // shared formatTime is byte-identical to the previous local implementation.
    if (!seconds || seconds <= 0) return '0:00'
    return formatTime(seconds)
  }

  function formatMediaType(mediaType) {
    if (!mediaType) return t('common.unknown')
    const types = {
      movie: t('movie.label'),
      episode: t('show.episode'),
      music: t('music'),
    }
    return types[mediaType] || mediaType
  }

  return { formatDate, formatRelativeTime, parseUtcDate, formatPlaybackTime, formatMediaType }
}
