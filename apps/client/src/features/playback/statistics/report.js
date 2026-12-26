import { api } from 'src/shared/api/client'

export const libraries = ['movies', 'shows', 'music', 'games', 'books', 'audiobooks']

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
      buckets.push({ start: date, plays: 0, seconds: 0 })
    }
    const last = buckets[buckets.length - 1]
    last.end = date
    last.plays += entry.plays
    last.seconds += entry.seconds
  }
  const short = new Intl.DateTimeFormat(locale, { day: 'numeric', month: 'short', timeZone: 'UTC' })
  const month = new Intl.DateTimeFormat(locale, {
    month: 'short',
    year: '2-digit',
    timeZone: 'UTC',
  })
  return buckets.map(({ start, end, plays, seconds }) => ({
    plays,
    seconds,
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
