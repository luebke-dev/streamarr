import { describe, it, expect } from 'vitest'
import {
  targets,
  neighbour,
  padReader,
  remoteAction,
  selectFilter,
  textField,
} from 'src/shared/navigation/tvNavigation'

describe('TV navigation', () => {
  it('includes accessible settings but skips disabled and nested controls', () => {
    const root = document.createElement('main')
    root.innerHTML = `<div role="switch">Sound</div><div role="radio">Fit</div>
      <div role="checkbox" aria-disabled="true">Disabled</div>
      <label class="q-field q-input">Field<input type="email"></label>
      <label class="q-field q-field--readonly">Protected<input readonly></label>
      <div role="slider" aria-readonly="true">Read only</div>
      <div role="slider" aria-label="Volume"></div>
      <input type="file">
      <div inert><button>Hidden</button></div>`
    for (const el of root.querySelectorAll('*')) el.getBoundingClientRect = () => ({ width: 80 })
    expect([...targets(root).keys()]).toEqual(['Sound', 'Fit', 'Field', 'Volume'])
  })
  it('keeps combo boxes, file selectors and the keyboard itself out of text editing', () => {
    const root = document.createElement('main')
    root.innerHTML =
      '<div class="q-field q-select"><input role="combobox"></div><input type="file"><div data-tv-keyboard><input></div>'
    for (const element of root.querySelectorAll('input, .q-field'))
      expect(textField(element)).toBeNull()
  })
  it('only offers filter input separately on searchable selects', () => {
    const root = document.createElement('label')
    root.className = 'q-select q-field'
    root.innerHTML = '<input type="search" role="combobox">'
    const input = root.firstChild
    expect(textField(root)).toBeNull()
    expect(selectFilter(root)).toBe(input)
    expect(selectFilter(input)).toBe(input)
    input.readOnly = true
    expect(selectFilter(root)).toBeNull()
    input.readOnly = false
    root.classList.remove('q-select')
    expect(selectFilter(root)).toBeNull()
  })
  it('distinguishes shoulder presses from physical media keys without key repeat', () => {
    const read = padReader()
    const pad = { index: 0, mapping: 'standard', axes: [], buttons: [] }
    pad.buttons[5] = true
    expect(read([pad], 0)).toEqual(['rightBumper'])
    expect(read([pad], 500)).toEqual([])
    pad.buttons[5] = false
    pad.buttons[4] = true
    expect(read([pad], 510)).toEqual(['leftBumper'])
    expect(remoteAction({ key: 'MediaFastForward' })).toBe('forward')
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

describe('video gamepad buttons', () => {
  it.each(['browser', 'SDL'])('switches once per deliberate %s trigger press', (source) => {
    const read = padReader()
    const sample = (left, right, active = true) => {
      const pad = { index: 0, mapping: 'standard', axes: [], buttons: [] }
      if (source === 'SDL') pad.triggers = [left, right]
      else {
        pad.buttons[6] = { value: left, pressed: left > 0.5 }
        pad.buttons[7] = { value: right, pressed: right > 0.5 }
      }
      return read([pad], performance.now(), active)
    }
    expect(sample(0, 0.6)).toEqual([])
    expect(sample(0, 0.8)).toEqual(['rightTrigger'])
    expect(sample(0, 0.45)).toEqual([])
    expect(sample(0, 1)).toEqual([])
    expect(sample(0.8, 0)).toEqual(['leftTrigger'])
    expect(sample(1, 1)).toEqual([])
    expect(sample(0, 0)).toEqual([])
    expect(sample(1, 1)).toEqual([])
    expect(sample(0, 1)).toEqual([])
    expect(sample(0, 0)).toEqual([])
    expect(sample(0, 1, false)).toEqual([])
    expect(sample(0, 1)).toEqual([])
    expect(sample(0, 0.1)).toEqual([])
    expect(sample(0, 0.95)).toEqual(['rightTrigger'])
  })
  it('only repeats volume adjustments, and leaves the rest of the app alone', () => {
    const read = padReader()
    const pad = { index: 1, mapping: 'standard', axes: [0, 0, 0, -0.9], buttons: [] }
    pad.buttons[8] = true
    expect(read([pad], 0)).toEqual([])
    read([], 10)
    expect(read([pad], 20, true)).toEqual(['volumeUp', 'view'])
    expect(read([pad], 100, true)).toEqual([])
    expect(read([pad], 400, true)).toEqual(['volumeUp'])
    pad.axes[3] = 0.28
    expect(read([pad], 720, true)).toEqual([])
    pad.axes[3] = 0.78
    expect(read([pad], 740, true)).toEqual(['volumeDown'])
  })
})
