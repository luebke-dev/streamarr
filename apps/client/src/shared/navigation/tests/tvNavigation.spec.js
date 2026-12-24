import { describe, it, expect } from 'vitest'
import { targets, neighbour, padReader, remoteAction } from 'src/shared/navigation/tvNavigation'

describe('TV navigation', () => {
  it('includes accessible settings but skips disabled and nested controls', () => {
    const root = document.createElement('main')
    root.innerHTML = `<div role="switch">Sound</div><div role="radio">Fit</div>
      <div role="checkbox" aria-disabled="true">Disabled</div>
      <div class="q-field q-field--editable">Field<div role="checkbox"></div></div>
      <div inert><button>Hidden</button></div>`
    for (const el of root.querySelectorAll('*')) el.getBoundingClientRect = () => ({ width: 80 })
    expect([...targets(root).keys()]).toEqual(['Sound', 'Fit', 'Field'])
  })
  it('uses physical positions and skips decorative items', () => {
    const grid = [
      ['a', 0, 0],
      ['b', 200, 0],
      ['c', 30, 160],
      ['d', 180, 160],
      ['label', 90, 0],
    ].map(([id, x, y]) => ({ id, x, y, width: 80, height: 80, decorative: id === 'label' }))
    expect(neighbour(grid, 'a', 'right')).toBe('b')
    expect(neighbour(grid, 'b', 'down')).toBe('d')
    expect(neighbour(grid, 'd', 'right')).toBe('d')
    expect(neighbour(grid, 'c', 'up')).toBe('a')
  })
  it('does not repeat A, resets after disconnect and repeats held directions', () => {
    const read = padReader()
    const pad = { index: 1, mapping: 'standard', buttons: [{ pressed: true }], axes: [0, 0] }
    expect(read([null, pad], 0)).toEqual(['activate'])
    expect(read([pad], 500)).toEqual([])
    read([], 600)
    expect(read([pad], 800)).toEqual(['activate'])
    pad.axes = [-0.8, 0.2]
    expect(read([pad], 900)).toEqual(['left'])
    expect(read([pad], 1100)).toEqual([])
    expect(read([pad], 1300)).toEqual(['left'])
    pad.axes = [0.2, 0.1]
    expect(read([pad], 1600)).toEqual([])
  })
  it('maps remote controls and respects text editing shortcuts', () => {
    expect(remoteAction({ key: 'Select' })).toBe('activate')
    expect(remoteAction({ keyCode: 10009 })).toBe('back')
    expect(remoteAction({ keyCode: 461 })).toBe('back')
    expect(remoteAction({ key: 'MediaPlayPause' })).toBe('toggle')
    expect(remoteAction({ key: 'ArrowRight', ctrlKey: true })).toBeUndefined()
  })
})

it('includes an inline admin sidebar without trapping focus and isolates temporary drawers', () => {
  const view = document.createElement('main')
  view.innerHTML = `<aside class="q-drawer q-drawer--standard">
    <nav data-tv-drawer="inline"><a href="/admin/settings">Settings</a></nav>
    </aside><button>Apply</button>`
  document.body.appendChild(view)
  try {
    for (const el of view.querySelectorAll('*')) el.getBoundingClientRect = () => ({ width: 80 })
    const keys = () =>
      [...targets().keys()].filter((key) => ['/admin/settings', 'Apply'].includes(key))
    expect(keys()).toEqual(['/admin/settings', 'Apply'])
    view.querySelector('aside').className = 'q-drawer q-drawer--mobile'
    expect(keys()).toEqual(['/admin/settings'])
    view.querySelector('nav').dataset.tvDrawer = 'closed'
    expect(keys()).toEqual(['Apply'])
  } finally {
    view.remove()
  }
})
