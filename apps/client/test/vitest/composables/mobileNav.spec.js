/**
 * The bottom bar must never highlight two tabs at once.
 *
 * Both cases below are regressions that were on the device before this function existed:
 * the home tab stayed blue behind an open library sheet, and behind the open search field.
 * On a phone that reads as a stuck button, and no build or lint step notices it.
 */

import { describe, it, expect } from 'vitest'

import { activeMobileTab, LIBRARY_PATHS } from 'src/composables/mobileNav'

describe('activeMobileTab', () => {
  it('maps each destination to its tab', () => {
    expect(activeMobileTab({ path: '/' })).toBe('home')
    expect(activeMobileTab({ path: '/search' })).toBe('search')

    for (const path of LIBRARY_PATHS) {
      expect(activeMobileTab({ path }), `${path} should belong to the library tab`).toBe('library')
    }
  })

  it('keeps the library tab active after opening viewing history from its sheet', () => {
    expect(activeMobileTab({ path: '/history' })).toBe('library')
    expect(activeMobileTab({ path: '/history', searchOpen: true })).toBe('search')
  })

  it('leaves other pages unhighlighted', () => {
    // A media detail or play page is not one of the four; claiming otherwise would send the
    // user back to a page they are not on.
    for (const path of ['/media/abc', '/play/abc', '/settings', '/lists/abc', '/admin/users']) {
      expect(activeMobileTab({ path }), `${path} is not a tab destination`).toBe(null)
    }
  })

  it('prefers the open sheet over the page beneath it', () => {
    expect(activeMobileTab({ path: '/', sheetOpen: true })).toBe('library')
    expect(activeMobileTab({ path: '/movies', sheetOpen: true })).toBe('library')
  })

  it('prefers the open search field over page and sheet', () => {
    expect(activeMobileTab({ path: '/', searchOpen: true })).toBe('search')
    expect(activeMobileTab({ path: '/movies', searchOpen: true })).toBe('search')
    expect(activeMobileTab({ path: '/movies', searchOpen: true, sheetOpen: true })).toBe('search')
  })

  it('returns at most one tab for any combination of state', () => {
    const paths = ['/', '/search', '/history', '/movies', '/settings', '/media/x']
    const flags = [false, true]

    for (const path of paths) {
      for (const searchOpen of flags) {
        for (const sheetOpen of flags) {
          const tab = activeMobileTab({ path, searchOpen, sheetOpen })
          // The contract is a single value; this asserts it stays one of the known ids
          // rather than, say, an array that a caller could render twice.
          expect([null, 'home', 'search', 'library']).toContain(tab)
        }
      }
    }
  })
})
