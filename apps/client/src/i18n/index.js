import enUS from './en-US'

export const DEFAULT_LOCALE = 'en-US'

// Only the default locale is bundled eagerly. Others load on demand via loadLocale().
export default {
  [DEFAULT_LOCALE]: enUS,
}

const loaders = {
  'de-DE': () => import('./de-DE'),
}

// A lazy locale is selectable even before vue-i18n has loaded its messages.
export const AVAILABLE_LOCALES = [DEFAULT_LOCALE, ...Object.keys(loaders)]

export function resolveUiLocale(
  preferred,
  fallback = navigator.language || navigator.languages?.[0],
) {
  for (const candidate of [preferred, fallback]) {
    if (typeof candidate !== 'string') continue
    if (AVAILABLE_LOCALES.includes(candidate)) return candidate
    const language = candidate.split('-')[0].toLowerCase()
    const match = AVAILABLE_LOCALES.find((locale) => locale.split('-')[0] === language)
    if (match) return match
  }
  return DEFAULT_LOCALE
}

export async function loadLocale(locale) {
  if (!Object.hasOwn(loaders, locale)) return null
  const mod = await loaders[locale]()
  return mod.default
}
