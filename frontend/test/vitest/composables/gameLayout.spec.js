import { expect, it, vi } from 'vitest'
import { ref } from 'vue'
import { gamePosition, useGameLayout } from 'src/composables/useGameLayout'
import { readPreferences, writePreferences } from 'src/utils/gamePreferences'

it('isolates layout drags and stores clamped coordinates only on save', () => {
  const controls = ref(readPreferences())
  const editor = useGameLayout(controls)
  const node = {
    dataset: { move: 'stick0' },
    getBoundingClientRect: () => ({ left: 110, top: 60, width: 50, height: 50 }),
    offsetParent: { getBoundingClientRect: () => ({ left: 10, top: 10, width: 250, height: 150 }) },
  }
  const input = {
    pointerId: 3,
    clientX: 120,
    clientY: 70,
    type: 'pointerdown',
    stopPropagation: vi.fn(),
    preventDefault: vi.fn(),
    currentTarget: { setPointerCapture: vi.fn() },
    target: { closest: (selector) => (selector === '[data-move]' ? node : null) },
  }
  editor.intercept(input)
  expect(input.stopPropagation).not.toHaveBeenCalled()
  editor.editLayout()
  editor.intercept(input)
  editor.intercept({ ...input, type: 'pointermove', clientX: 500, clientY: 45 })
  expect(input.stopPropagation).toHaveBeenCalledTimes(2)
  expect(editor.positions.value.stick0).toEqual({ x: 1, y: 0.25 })
  expect(controls.value.touchLayout).toEqual({})
  editor.finishLayout(true)
  writePreferences(controls.value)
  expect(gamePosition(readPreferences().touchLayout.stick0)).toMatchObject({
    left: '100%',
    top: '25%',
  })
  editor.editLayout()
  editor.resetLayout()
  editor.finishLayout(false)
  expect(editor.positions.value.stick0.x).toBe(1)
  editor.editLayout()
  editor.resetLayout()
  editor.finishLayout(true)
  expect(controls.value.touchLayout).toEqual({})
  localStorage.clear()
})

it('saves sizes with positions and discards edits without mutating saved controls', () => {
  const controls = ref({ touchLayout: { abxy: { x: 0.4, y: 0.6, size: 125 } } })
  const editor = useGameLayout(controls)
  editor.editLayout()
  editor.selected.value = 'abxy'
  editor.size.value = 155
  expect(editor.positions.value.abxy).toEqual({ x: 0.4, y: 0.6, size: 155 })
  expect(controls.value.touchLayout.abxy.size).toBe(125)
  editor.finishLayout(false)
  expect(editor.positions.value.abxy.size).toBe(125)
  editor.editLayout()
  editor.selected.value = 'pip'
  editor.size.value = 300
  editor.finishLayout(true)
  expect(controls.value.touchLayout.pip.size).toBe(200)
  expect(gamePosition(controls.value.touchLayout.abxy).zoom).toBe(1.25)
})
