export const libraryKeys = ['movies', 'series', 'games', 'books', 'music']
export const libraryPermissionKey = (type) => (type === 'SHOWS' ? 'series' : type.toLowerCase())
export const libraryLabel = (t, key) => t(key === 'series' ? 'shows' : key)
export function timeNotice(event, t, locale) {
  const { library, remaining_seconds: seconds } = event || {}
  if (!libraryKeys.includes(library) || !Number.isInteger(seconds) || seconds < 0) return null
  return t(seconds ? 'access.timeAlert' : 'access.ended', {
    library: libraryLabel(t, library),
    time: remainingTime(seconds, locale),
  })
}

export const dayOptions = (locale) => {
  const format = new Intl.DateTimeFormat(locale, { weekday: 'short', timeZone: 'UTC' })
  return Array.from({ length: 7 }, (_, value) => ({
    value,
    label: format.format(Date.UTC(2024, 0, 1 + value)),
  }))
}
export function localZone() {
  return Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC'
}
export function validZone(value) {
  try {
    return !!value && !!new Intl.DateTimeFormat('en', { timeZone: value })
  } catch {
    return false
  }
}
export function newClock() {
  return { timezone: localZone(), windows: [], budgets: [] }
}
export const periodMax = { day: 1440, week: 10080, month: 44640, rolling: 44640 }
export function remainingTime(value, locale) {
  const seconds = Math.max(0, Number(value) || 0)
  const minutes = Math.floor(seconds / 60)
  const number = (num, unit) =>
    new Intl.NumberFormat(locale, { style: 'unit', unit, unitDisplay: 'short' }).format(num)
  if (seconds > 0 && minutes === 0) return number(Math.ceil(seconds), 'second')
  return [
    minutes >= 60 && number(Math.floor(minutes / 60), 'hour'),
    (minutes === 0 || minutes % 60 !== 0) && number(minutes % 60, 'minute'),
  ]
    .filter(Boolean)
    .join(' ')
}
export function localDate(value, locale) {
  return new Intl.DateTimeFormat(locale, { dateStyle: 'short', timeStyle: 'short' }).format(
    new Date(value),
  )
}

export const loginDays = [
  'monday',
  'tuesday',
  'wednesday',
  'thursday',
  'friday',
  'saturday',
  'sunday',
]
export const hour = (value) => String(value).padStart(2, '0') + ':00'
