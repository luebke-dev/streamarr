import { expect, it, vi } from 'vitest'
import { ref } from 'vue'
import {
  gamePosition,
  useGameLayout,
  useGameControlProfile,
} from 'src/features/gaming/controllers/useGameLayout'
import { readPreferences, writePreferences } from 'src/features/gaming/sessions/gamePreferences'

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

it('restores a title-specific layout across sessions without changing the device default or audio', () => {
  localStorage.clear()
  const original = { abxy: { x: 0.6, y: 0.4, size: 130 } }
  writePreferences({ ...readPreferences(), touchLayout: original, touchOpacity: 73 })
  const rdr = useGameControlProfile('rdr')
  expect(rdr.personal.value).toBe(false)
  rdr.selectProfile(true)
  expect(rdr.controls.value.touchLayout).toEqual(original)
  rdr.controls.value.touchLayout.abxy.size = 165
  rdr.controls.value.touchMode = 'mouse'
  rdr.controls.value.lockLeft = false
  writePreferences({ ...readPreferences(), pipVideoVolume: 43 })
  rdr.controls.value.touchOpacity = 37
  expect(readPreferences().pipVideoVolume).toBe(43)
  expect(readPreferences().touchLayout).toEqual(original)
  const wow = useGameControlProfile('wow')
  expect(wow.controls.value.touchOpacity).toBe(73)
  expect(wow.controls.value.lockLeft).toBe(true)
  wow.selectProfile(true)
  wow.controls.value.lockRadius = 200
  const resumed = useGameControlProfile('rdr')
  expect(resumed.personal.value).toBe(true)
  expect(resumed.controls.value).toMatchObject({
    touchLayout: { abxy: { size: 165 } },
    touchMode: 'mouse',
    touchOpacity: 37,
    lockLeft: false,
  })
  resumed.selectProfile(false)
  expect(resumed.controls.value.touchLayout).toEqual(original)
  const again = useGameControlProfile('rdr')
  expect(again.personal.value).toBe(false)
  again.selectProfile(true)
  expect(again.controls.value.touchLayout.abxy.size).toBe(165)
  expect(useGameControlProfile('wow').controls.value.lockRadius).toBe(200)
  localStorage.clear()
})

it('loads the signed-in controller layouts and syncs edits without stream settings', async () => {
  localStorage.clear()
  const auth = {
    user: { guid: 'user' },
    fetchGamingPreferences: async () => ({
      controller_profiles: {
        default: { touchScale: 81 },
        game: { active: true, controls: { touchScale: 85 } },
        other: { active: true },
      },
    }),
    updateGamingPreferences: vi.fn(async () => ({})),
  }
  const layout = useGameControlProfile('game', auth)
  await Promise.resolve()
  expect(layout.controls.value.touchScale).toBe(85)
  expect(auth.updateGamingPreferences).not.toHaveBeenCalled()
  layout.controls.value.touchScale = 94
  layout.flush()
  const { controller_profiles: profiles } = auth.updateGamingPreferences.mock.calls[0][0]
  expect(profiles.game.controls.touchScale).toBe(94)
  expect(profiles.default.touchScale).toBe(81)
  expect(profiles.other.active).toBe(true)
  expect(profiles.default.bitrate).toBeUndefined()
  localStorage.clear()
})

it('edits the synced default in settings without replacing game-specific layouts', () => {
  localStorage.clear()
  const auth = { updateGamingPreferences: vi.fn(async () => ({})) }
  const layout = useGameControlProfile(null, auth)
  const game = { active: true, controls: { touchOpacity: 33 } }
  layout.applyProfiles({ controller_profiles: { default: { touchOpacity: 70 }, game } })
  expect(layout.controls.value.touchOpacity).toBe(70)
  expect(auth.updateGamingPreferences).not.toHaveBeenCalled()
  layout.controls.value.lockRadius = 185
  layout.flush()
  const { controller_profiles: profiles } = auth.updateGamingPreferences.mock.calls[0][0]
  expect(profiles.default.lockRadius).toBe(185)
  expect(profiles.game).toEqual(game)
  expect(readPreferences().lockRadius).toBe(185)
  localStorage.clear()
})

it('keeps desktop input preferences tied to the selected game layout', () => {
  localStorage.clear()
  const first = useGameControlProfile('rdr')
  first.selectProfile(true)
  first.controls.value.deadzone = 0.25
  first.controls.value.relative = false
  first.controls.value.mouseSpeed = 1.6
  const another = useGameControlProfile('other')
  expect(another.controls.value).toMatchObject({ relative: true, mouseSpeed: 1, deadzone: 0.15 })
  const restored = useGameControlProfile('rdr')
  expect(restored.controls.value).toMatchObject({
    relative: false,
    mouseSpeed: 1.6,
    deadzone: 0.25,
  })
  restored.selectProfile(false)
  expect(restored.controls.value.relative).toBe(true)
  localStorage.clear()
})

it('snaps centers and undoes one drag at a time without losing bindings', () => {
  const controls = ref({ touchLayout: {} })
  const editor = useGameLayout(controls)
  editor.editLayout()
  const id = 'action-wow'
  editor.action(id, { items: [{ code: 'KeyB' }] })
  const node = {
    dataset: { move: id },
    getBoundingClientRect: () => ({ left: 10, top: 10, width: 40, height: 40 }),
    offsetParent: { getBoundingClientRect: () => ({ left: 0, top: 0, width: 400, height: 200 }) },
  }
  const e = {
    pointerId: 1,
    clientX: 30,
    clientY: 30,
    target: { closest: (s) => (s === '[data-move]' ? node : null) },
    currentTarget: { setPointerCapture: vi.fn() },
    stopPropagation: vi.fn(),
    preventDefault: vi.fn(),
  }
  editor.grid.value = true
  editor.intercept({ ...e, type: 'pointerdown' })
  for (const clientX of [70, 98, 195])
    editor.intercept({ ...e, type: 'pointermove', clientX, clientY: 99 })
  expect(editor.guide.value).toEqual({ x: 200, y: 100 })
  editor.intercept({ ...e, type: 'pointerup' })
  expect(editor.positions.value[id].x).toBe(0.5)
  editor.undo()
  expect(editor.positions.value[id].x).toBe(0.32)
  editor.action(id, null)
  expect(editor.positions.value[id]).toBeUndefined()
  editor.undo()
  editor.finishLayout(true)
  expect(controls.value.touchLayout[id].items[0].code).toBe('KeyB')
})

it('copies a legacy WoW setup and restores each character including independent RT scripts', async () => {
  localStorage.clear()
  const original = {
    active: true,
    controls: {
      touchLayout: {
        'action-rt': {
          script: true,
          gapSeconds: 1,
          items: [{ code: 'Pad2', mods: ['Pad7'], repeatSeconds: 30 }],
        },
      },
    },
  }
  const auth = { updateGamingPreferences: vi.fn(async () => ({})) }
  const wow = useGameControlProfile('wow', auth)
  wow.applyProfiles({
    controller_profiles: { default: { touchScale: 87 }, wow: original, other: { active: true } },
  })
  const l = wow.layouts
  l.rename('Tank')
  l.copy(' Mage ')
  l.copy('mage')
  expect(l.game.value.list.map((p) => p.name)).toEqual(['Tank', 'Mage'])
  const interval = (x) => x.controls.value.touchLayout['action-rt'].items[0]
  interval(wow).repeatSeconds = 15
  l.choose(0)
  expect(interval(wow).repeatSeconds).toBe(30)
  l.choose(1)
  wow.flush()
  const cloud = JSON.parse(JSON.stringify(auth.updateGamingPreferences.mock.calls[0][0]))
  expect(cloud.controller_profiles.other.active).toBe(true)
  expect(cloud.controller_profiles.wow.controls.touchLayout['action-rt'].gapSeconds).toBe(1)
  expect(interval(useGameControlProfile('wow')).repeatSeconds).toBe(15)
  localStorage.clear()
  const restored = useGameControlProfile('wow')
  restored.applyProfiles(cloud)
  expect(interval(restored).repeatSeconds).toBe(15)
  restored.selectProfile(false)
  expect(restored.controls.value.touchScale).toBe(87)
  restored.selectProfile(true)
  restored.layouts.remove()
  expect(interval(restored).repeatSeconds).toBe(30)
  expect(useGameControlProfile('wow').layouts.game.value.list).toHaveLength(1)
  localStorage.clear()
})
