import { expect, it, vi } from 'vitest'
import { h, nextTick } from 'vue'
import { mount } from '@vue/test-utils'
import SearchGrid from '../SearchGrid.vue'
import { posterRows } from '../posterRows'
import { getItemType } from 'src/shared/composables/useMediaFormatters'

const kinds = ['movie', 'artist', 'album', 'show', 'game', 'song', 'book', 'music']
const metrics = { width: 648, height: 225, gap: 16 }
const classify = (type) => type

it('fits covers and portraits in order without dropping an item at a row break', () => {
  const rows = posterRows(kinds, classify, metrics)
  expect(rows.map((row) => row.start)).toEqual([0, 3, 6])
  expect(rows.map((row) => row.tracks)).toEqual([
    ['150px', '225px', '225px'],
    ['150px', '150px', '225px'],
    ['150px', '225px'],
  ])
})

it('preserves the full width of a music cover on a two-column phone', () => {
  const phone = { width: 310, height: 225, gap: 10 }
  const items = [{ media_type: 'MOVIES' }, { type: 'show' }, { music_type: 'track' }]
  expect(posterRows(items, getItemType, phone)).toEqual([
    { start: 0, tracks: ['150px', '150px'], center: false },
    { start: 2, tracks: ['225px'], center: true },
  ])
})

it('uses the same row height and ordering after resizing or appending', () => {
  const items = Array.from({ length: 130 }, (_, i) => kinds[i % kinds.length])
  for (const count of [1, 13, 130]) {
    for (const columns of [2, 3, 4, 8, 12]) {
      const width = 193.25 * columns + (columns - 1) * 16
      const rows = posterRows(items.slice(0, count), classify, {
        ...metrics,
        width,
        height: 193.25 * 1.5,
      })
      let index = 0
      for (const row of rows) {
        expect(row.start).toBe(index)
        index += row.tracks.length
        const occupied = row.tracks.reduce((total, t) => total + parseFloat(t) + 16, -16)
        expect(occupied).toBeLessThanOrEqual(width)
      }
      expect(index).toBe(count)
    }
  }
})

it('reflows mounted results when couch mode resizes the track but not the container', async () => {
  let track = 150
  const resize = new Map()
  vi.stubGlobal(
    'ResizeObserver',
    class {
      constructor(callback) {
        this.callback = callback
      }
      observe(node) {
        resize.set(node, this.callback)
      }
      disconnect() {
        resize.clear()
      }
    },
  )
  const rect = vi
    .spyOn(HTMLElement.prototype, 'getBoundingClientRect')
    .mockImplementation(function () {
      return new DOMRect(0, 0, this.matches('.poster-column') ? track : metrics.width, 0)
    })
  let grid
  try {
    grid = mount(SearchGrid, {
      attachTo: document.body,
      props: { items: kinds, cardType: classify },
      attrs: { class: 'results-grid', style: '--caption-height: 70px; column-gap: 16px' },
      slots: { default: ({ item, index }) => h('span', index + '-' + item) },
    })
    await nextTick()
    const firstLine = () =>
      grid
        .get('.poster-line')
        .findAll('span')
        .map((item) => item.text())
    expect(firstLine()).toEqual(['0-movie', '1-artist', '2-album'])
    track = 190
    resize.get(grid.get('.poster-column').element)()
    await nextTick()
    expect(firstLine()).toEqual(['0-movie', '1-artist'])
    expect(grid.findAll('.poster-line')[1].get('span').text()).toBe('2-album')
  } finally {
    grid?.unmount()
    rect.mockRestore()
    vi.unstubAllGlobals()
  }
})
