import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { effectScope, nextTick } from 'vue'
import { createMemoryHistory, createRouter } from 'vue-router'
import { useHeaderSearch } from 'src/features/search/useHeaderSearch'

describe('header search', () => {
  let router, scope, search

  beforeEach(async () => {
    vi.useFakeTimers()
    router = createRouter({
      history: createMemoryHistory(),
      routes: ['/', '/search', '/movies'].map((path) => ({ path, component: {} })),
    })
    await router.push('/movies')
    scope = effectScope()
    search = scope.run(() => useHeaderSearch(router))
  })

  afterEach(() => {
    scope.stop()
    vi.useRealTimers()
  })

  it('waits for two characters, then opens one results page for the latest term', async () => {
    const push = vi.spyOn(router, 'push')
    search.openSearch()
    search.updateSearch(' d ')
    await vi.advanceTimersByTimeAsync(500)
    search.updateSearch('du')
    await vi.advanceTimersByTimeAsync(100)
    search.updateSearch(' dune ')
    await vi.advanceTimersByTimeAsync(199)
    expect(push).not.toHaveBeenCalled()
    await vi.advanceTimersByTimeAsync(1)
    expect(push).toHaveBeenCalledTimes(1)
    expect(router.currentRoute.value.fullPath).toBe('/search?q=dune')
    expect(search.searchMode.value).toBe(true)
  })

  it('submits immediately on Enter, preserves filters and returns to the previous page in one step', async () => {
    search.openSearch()
    search.updateSearch('dune')
    await search.submitSearch()
    await router.replace({ query: { q: 'dune', media_type: 'BOOKS', years: ['1965', '1984'] } })
    const replace = vi.spyOn(router, 'replace')
    search.updateSearch('dune messiah')
    await search.submitSearch()
    await vi.runAllTimersAsync()
    expect(replace).toHaveBeenCalledTimes(1)
    expect(router.currentRoute.value.query).toEqual({
      q: 'dune messiah',
      media_type: 'BOOKS',
      years: ['1965', '1984'],
    })
    router.back()
    await vi.runAllTimersAsync()
    expect(router.currentRoute.value.path).toBe('/movies')
    expect(search.searchMode.value).toBe(false)
  })

  it('reopens the current query, cancels pending edits on close and clears only the text on delete', async () => {
    await router.push('/search?q=dune&media_type=BOOKS')
    search.openSearch()
    expect(search.searchQuery.value).toBe('dune')
    search.updateSearch('other')
    search.closeSearch()
    await vi.runAllTimersAsync()
    expect(router.currentRoute.value.query.q).toBe('dune')
    search.openSearch()
    search.updateSearch('draft')
    search.updateSearch('')
    await vi.runAllTimersAsync()
    expect(router.currentRoute.value.query).toEqual({ media_type: 'BOOKS' })
    expect(search.searchMode.value).toBe(true)
  })

  it('cancels a pending search when navigating elsewhere or disposing the layout', async () => {
    search.openSearch()
    search.updateSearch('dune')
    await router.push('/')
    await nextTick()
    expect(search.searchMode.value).toBe(false)
    await vi.runAllTimersAsync()
    expect(router.currentRoute.value.path).toBe('/')
    search.openSearch()
    search.updateSearch('dune')
    scope.stop()
    await vi.runAllTimersAsync()
    expect(router.currentRoute.value.path).toBe('/')
  })

  it('uses the same filters and history for controller search and cancels pending header edits', async () => {
    await router.push('/search?q=dune&media_type=BOOKS')
    search.openSearch()
    search.updateSearch('edited')
    const keyboard = search.controllerSearch()
    expect(keyboard.query).toBe('edited')
    expect(search.searchMode.value).toBe(false)
    await keyboard.submit('  dune messiah ')
    await vi.runAllTimersAsync()
    expect(router.currentRoute.value.query).toEqual({ q: 'dune messiah', media_type: 'BOOKS' })
    expect(search.controllerSearch().query).toBe('dune messiah')
  })
})
