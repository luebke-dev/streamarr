import { expect, it, vi } from 'vitest'
import { orderedPages } from 'src/features/books/bookPages'
import { bookGestures } from 'src/features/books/bookGestures'

it('orders comic pages numerically and excludes metadata', () => {
  const files = ['10.jpg', 'notes.txt', '__MACOSX/1.png', 'folder/._3.jpg', '2.PNG', '1.webp']
  expect(orderedPages(files.map((name) => ({ name }))).map((f) => f.name)).toEqual([
    '1.webp',
    '2.PNG',
    '10.jpg',
  ])
})

it('only turns pages for deliberate horizontal single-touch swipes', () => {
  const turn = vi.fn()
  const gestures = bookGestures(turn)
  const start = { clientX: 200, clientY: 100 }
  function swipe(x, y, count = 1) {
    gestures.touchstart({ touches: Array(count).fill(start) })
    gestures.touchend({ changedTouches: [{ clientX: x, clientY: y }] })
  }
  swipe(220, 100)
  swipe(350, 300)
  swipe(80, 100, 2)
  expect(turn).not.toHaveBeenCalled()
  swipe(80, 100)
  swipe(350, 100)
  expect(turn.mock.calls).toEqual([[1], [-1]])
})

it('uses the visible viewport for EPUB edge taps several pages into a chapter', () => {
  const turn = vi.fn()
  const gestures = bookGestures(turn)
  const frameElement = {
    getBoundingClientRect: () => ({ left: -1600 }),
    ownerDocument: { defaultView: { innerWidth: 400 } },
  }
  const target = {
    ownerDocument: { defaultView: { frameElement, innerWidth: 8000, getSelection: () => null } },
  }
  for (const clientX of [1620, 1800, 1980]) gestures.click({ target, clientX })
  expect(turn.mock.calls).toEqual([[-1], [1]])
})
