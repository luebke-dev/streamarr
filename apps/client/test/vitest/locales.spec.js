import { expect, it } from 'vitest'
import messages, { AVAILABLE_LOCALES, ensureLocale, loadLocale, resolveUiLocale } from 'src/i18n'
import { UI_LANGUAGES, MEDIA_LANGUAGES, SUBTITLE_LANGUAGES } from 'src/shared/utils/mediaLanguages'

// Only the test bundle loads both languages and their individual feature files.
const files = import.meta.glob(['../../src/i18n/*/*.js', '!../../src/i18n/*/index.js'], {
  eager: true,
  import: 'default',
})

function signature(value) {
  if (typeof value === 'string') return [...new Set(value.match(/\{[a-zA-Z0-9_]+\}/g))].sort()
  return Object.fromEntries(Object.entries(value).map(([key, child]) => [key, signature(child)]))
}

it('offers exactly the shipped interface translations, including lazy ones', async () => {
  const bundles = Object.keys(import.meta.glob('../../src/i18n/*/index.js')).map((path) =>
    path.split('/').at(-2),
  )
  expect(UI_LANGUAGES.map((language) => language.value)).toEqual(AVAILABLE_LOCALES)
  expect([...AVAILABLE_LOCALES].sort()).toEqual(bundles.sort())
  for (const { value, label } of UI_LANGUAGES) {
    expect(label).toBeTruthy()
    expect(messages[value] ?? (await loadLocale(value))).toBeTruthy()
  }
  for (const languages of [MEDIA_LANGUAGES, SUBTITLE_LANGUAGES]) {
    expect(languages.some(({ value }) => value === 'fr')).toBe(true)
  }
})

it('registers a language only once without affecting the active messages on failure', async () => {
  const bundles = new Map(Object.entries(messages))
  const i18n = {
    get availableLocales() {
      return [...bundles.keys()]
    },
    setLocaleMessage(locale, data) {
      expect(bundles.has(locale)).toBe(false)
      bundles.set(locale, data)
    },
  }
  for (const locale of ['en-US', 'de-DE', 'de-DE']) {
    expect(await ensureLocale(i18n, locale)).toBe(true)
  }
  expect(await ensureLocale(i18n, 'unknown')).toBe(false)
  expect(bundles.get('de-DE').setupGuide.network).toBeTruthy()
  expect(bundles.size).toBe(2)
})

it('uses a supported interface language for regional or unavailable preferences', () => {
  expect(resolveUiLocale('de-AT', 'en-US')).toBe('de-DE')
  expect(resolveUiLocale('fr-FR', 'de-DE')).toBe('de-DE')
  expect(resolveUiLocale('fr-FR', 'de')).toBe('de-DE')
  expect(resolveUiLocale(null, 'ja-JP')).toBe('en-US')
})

it('keeps German lazy and both locales complete, with matching interpolation fields', async () => {
  expect(Object.keys(messages)).toEqual(['en-US'])
  const de = await loadLocale('de-DE')
  expect(signature(de)).toEqual(signature(messages['en-US']))
  expect(await loadLocale('unknown')).toBeNull()
})

it('registers each feature namespace exactly once in both locales', async () => {
  const layouts = {}
  for (const [locale, merged] of [
    ['en-US', messages['en-US']],
    ['de-DE', await loadLocale('de-DE')],
  ]) {
    const index = {}
    for (const [path, resource] of Object.entries(files)) {
      if (!path.includes('/' + locale + '/')) continue
      for (const key of Object.keys(resource)) {
        expect(index[key], path + ' repeats ' + key).toBeUndefined()
        index[key] = path.split('/').pop()
      }
    }
    expect(Object.keys(index).sort()).toEqual(Object.keys(merged).sort())
    layouts[locale] = index
  }
  expect(layouts['de-DE']).toEqual(layouts['en-US'])
})
