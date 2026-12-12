/**
 * The phone bottom bar's labels must exist in every locale.
 *
 * A missing label does not fail the build: `t()` returns the key itself, so the bar would
 * read "mobileNav.library" under the icon. That is exactly the kind of defect a reviewer
 * sees on a phone and nobody sees in CI, so it is pinned here.
 */

import { describe, it, expect } from 'vitest'

import enUS from 'src/i18n/en-US'
import deDE from 'src/i18n/de-DE'

/** The keys `MainLayout.vue` looks up for the bottom bar. */
const REQUIRED = ['label', 'home', 'search', 'library']

describe('mobile bottom navigation labels', () => {
  it.each([
    ['de-DE', deDE],
    ['en-US', enUS],
  ])('%s defines every label', (_name, locale) => {
    expect(locale.mobileNav, `${_name} has no mobileNav block`).toBeTruthy()

    for (const key of REQUIRED) {
      const value = locale.mobileNav[key]
      expect(value, `${_name} is missing mobileNav.${key}`).toBeTruthy()
      expect(value.trim(), `${_name} has an empty mobileNav.${key}`).not.toBe('')
    }
  })

  it('does not label two tabs identically', () => {
    // Two indistinguishable tabs would be a copy/paste slip that no assertion above
    // catches, because every individual value would still be present.
    for (const [name, locale] of [
      ['de-DE', deDE],
      ['en-US', enUS],
    ]) {
      const labels = ['home', 'search', 'library'].map((k) => locale.mobileNav[k])
      expect(new Set(labels).size, `${name} repeats a label: ${labels.join(', ')}`).toBe(
        labels.length,
      )
    }
  })
})
