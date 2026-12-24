import { expect, it } from 'vitest'
import messages, { loadLocale } from 'src/i18n'

// Only the test bundle loads both languages and their individual feature files.
const files = import.meta.glob(['../../src/i18n/*/*.js', '!../../src/i18n/*/index.js'], {
  eager: true,
  import: 'default',
})

function signature(value) {
  if (typeof value === 'string') return [...new Set(value.match(/\{[a-zA-Z0-9_]+\}/g))].sort()
  return Object.fromEntries(Object.entries(value).map(([key, child]) => [key, signature(child)]))
}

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
