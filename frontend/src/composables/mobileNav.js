/**
 * Which tab the phone bottom bar shows as active.
 *
 * This lives in its own module because it produced two defects in a row while it was four
 * separate boolean expressions inside the layout: the home tab stayed highlighted behind an
 * open library sheet, and behind the open search field. Both looked like a stuck button.
 *
 * Stated once as "exactly one tab, or none", it cannot say two things at the same time.
 */

/** Routes that are libraries; they share one tab. */
export const LIBRARY_PATHS = ['/movies', '/shows', '/games', '/music', '/books']

/**
 * @param {object} state
 * @param {string} state.path     Current route path, without query or hash.
 * @param {boolean} [state.searchOpen]  The title bar's search field is open.
 * @param {boolean} [state.sheetOpen]   The library sheet is open.
 * @returns {'home'|'search'|'library'|null} `null` outside the three destinations.
 */
export function activeMobileTab({ path, searchOpen = false, sheetOpen = false }) {
  // An overlay wins over the page beneath it: what the user sees is the field or the
  // sheet, not the page whose tab happened to be highlighted when they opened it.
  if (searchOpen) return 'search'
  if (sheetOpen) return 'library'

  if (path === '/') return 'home'
  if (path === '/search') return 'search'
  if (LIBRARY_PATHS.includes(path)) return 'library'

  // A detail page, a play page, settings, **history**: none of the bar's destinations. No tab
  // is highlighted, which is the truthful answer. History lost its tab on request and is
  // reached from the drawer on larger screens.
  return null
}
