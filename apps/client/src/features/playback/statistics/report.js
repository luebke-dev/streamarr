import { api } from 'src/shared/api/client'
import { libraries } from 'src/shared/utils/libraryColors'

// Keep a stable order even if the busiest library changes between days.
export function libraryParts(rows, measure) {
  const parts = []
  for (const key of libraries) {
    const value = measure ? rows?.[key]?.[measure] : rows?.[key]
    if (value > 0) parts.push({ key, value })
  }
  return parts
}

export function describeParts(parts, measure, t, locale) {
  return parts.map(({ key, value }) => {
    const label =
      measure === 'seconds' ? usageTime(value, locale) : t('statistics.playCount', value)
    return t('statistics.media.' + key) + ' · ' + label
  })
}

export async function fetchStatistics({ server, userGuid, days, library }) {
  const path = server
    ? '/api/users/stats'
    : userGuid
      ? '/api/users/' + encodeURIComponent(userGuid) + '/stats'
      : '/api/viewing-history/stats'
  const { data } = await api.get(path, {
    params: {
      days,
      timezone: Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC',
      ...(library && { library }),
    },
  })
  return data
}

// The API already buckets by the viewer's time zone. Rendering the date
// as another local timestamp would move some users back one day.
export function timelineGroups(timeline, locale) {
  const group = timeline.length > 100 ? 'month' : timeline.length > 31 ? 'week' : 'day'
  const buckets = []
  for (const entry of timeline) {
    const date = new Date(entry.date + 'T00:00:00Z')
    if (
      !buckets.length ||
      group === 'day' ||
      (group === 'week' && date.getUTCDay() === 1) ||
      (group === 'month' && date.getUTCDate() === 1)
    ) {
      buckets.push({ start: date, plays: 0, seconds: 0, libraries: {} })
    }
    const last = buckets[buckets.length - 1]
    last.end = date
    last.plays += entry.plays
    last.seconds += entry.seconds
    for (const key of libraries) {
      const data = entry.libraries?.[key]
      if (!data) continue
      const totals = (last.libraries[key] ??= { plays: 0, seconds: 0 })
      totals.plays += data.plays
      totals.seconds += data.seconds
    }
  }
  const short = new Intl.DateTimeFormat(locale, { day: 'numeric', month: 'short', timeZone: 'UTC' })
  const month = new Intl.DateTimeFormat(locale, {
    month: 'short',
    year: '2-digit',
    timeZone: 'UTC',
  })
  return buckets.map(({ start, end, plays, seconds, libraries }) => ({
    plays,
    seconds,
    libraries,
    tick: (group === 'month' ? month : short).format(start),
    label: start === end ? short.format(start) : short.formatRange(start, end),
  }))
}

export function usageTime(seconds, locale) {
  const part = (amount, unit) =>
    new Intl.NumberFormat(locale, {
      style: 'unit',
      unit,
      unitDisplay: 'narrow',
    }).format(amount)
  if (seconds < 60) return part(seconds, 'second')
  const hours = Math.floor(seconds / 3600)
  const minutes = Math.floor(seconds / 60) % 60
  return [hours && part(hours, 'hour'), minutes && part(minutes, 'minute')]
    .filter(Boolean)
    .join(' ')
}

export function intensity(value, highest) {
  if (!value || !highest) return 0
  return Math.round((1000 * value) / highest) / 10
}
