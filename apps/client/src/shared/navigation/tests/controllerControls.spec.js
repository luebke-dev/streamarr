import { afterEach, describe, expect, it, vi } from 'vitest'
import { controllerHints } from '../controllerHints'
import { sliderEdit } from '../controllerSlider'

function makeSlider() {
  const track = document.body.appendChild(document.createElement('div'))
  track.setAttribute('role', 'slider')
  const events = []
  for (const type of ['keydown', 'keyup']) {
    track.addEventListener(type, (event) => events.push([type, event.key, event.bubbles]))
  }
  const editing = sliderEdit()
  const send = (action, scope = document) => editing.handle(action, track, scope)
  return { track, events, send, editing }
}

afterEach(() => {
  document.body.replaceChildren()
  vi.useRealTimers()
})

describe('controller adjustments', () => {
  it('only steps while editing and commits once when leaving a slider', () => {
    const { track, events, send, editing } = makeSlider()
    expect(send('left')).toBe(false)
    expect(send('activate')).toBe(true)
    expect(track.hasAttribute('data-tv-adjusting')).toBe(true)
    for (const key of ['left', 'right', 'leftBumper', 'rightBumper', 'back']) {
      expect(send(key)).toBe(true)
    }
    editing.finish()
    expect(track.hasAttribute('data-tv-adjusting')).toBe(false)
    expect(events).toEqual([
      ['keydown', 'ArrowLeft', false],
      ['keydown', 'ArrowRight', false],
      ['keydown', 'PageDown', false],
      ['keydown', 'PageUp', false],
      ['keyup', 'PageUp', false],
    ])
  })

  it('stops handling keys when a dialog takes focus or the slider disappears', () => {
    const { track, send, events } = makeSlider()
    send('activate')
    send('right')
    expect(send('left', document.createElement('div'))).toBe(false)
    expect(events.at(-1)).toEqual(['keyup', 'ArrowRight', false])
    send('activate')
    send('left')
    track.remove()
    expect(send('right')).toBe(false)
    expect(events).toHaveLength(3)
  })

  it.each(['aria-disabled', 'aria-readonly'])('does not adjust %s controls', (attribute) => {
    const { track, send, events } = makeSlider()
    track.setAttribute(attribute, 'true')
    send('activate')
    expect(send('left')).toBe(false)
    expect(events).toHaveLength(0)
  })
})

describe('controller shortcuts', () => {
  it('only shows after pad input, follows the active control and times out after the last press', () => {
    vi.useFakeTimers()
    const { track, send } = makeSlider()
    const hints = controllerHints()
    hints.update(track)
    expect(hints.state.value).toBeNull()
    hints.wake()
    hints.update(track)
    expect(hints.state.value.keys).toContainEqual(['A', 'couch.adjust'])
    vi.advanceTimersByTime(3000)
    send('activate')
    hints.wake()
    hints.update(track)
    vi.advanceTimersByTime(1500)
    expect(hints.state.value.keys).toContainEqual(['LB / RB', 'couch.jump'])
    vi.advanceTimersByTime(2500)
    hints.update(track)
    expect(hints.state.value).toBeNull()
  })

  it('moves out of the way of the selected button and hides on input change', () => {
    const button = document.body.appendChild(document.createElement('button'))
    button.setAttribute('data-tv-play', '')
    button.getBoundingClientRect = () => ({ bottom: window.innerHeight - 4 })
    const hints = controllerHints()
    hints.wake()
    hints.update(button)
    expect(hints.state.value.top).toBe(true)
    expect(hints.state.value.keys).toContainEqual(['X', 'common.play'])
    hints.hide()
    expect(hints.state.value).toBeNull()
  })
})
