import { expect, it } from 'vitest'
import { desktopGameHud } from 'src/features/gaming/streaming/desktopGameHud'

const base = {
  title: 'RDR2',
  clock: '19:50',
  elapsed: '15:30',
  shown: () => true,
  quality: { rumbleStrength: 67 },
  locked: true,
  stats: { fps: 119.9, mbps: '30.2', rtt: 12 },
}

it('shows only enabled fields and puts media before broadcast', () => {
  const hud = desktopGameHud({
    ...base,
    shown: (key) => key !== 'gameClock',
    media: { title: 'Series', detail: 'S1 E2' },
    broadcast: { status: 'live', viewerLabel: '8 viewers' },
  })
  expect(hud.lines).toEqual([
    'RDR2',
    '120 FPS   ·   12 ms   ·   30.2 Mbit/s',
    'Series   ·   S1 E2',
    'LIVE   ·   8 viewers',
  ])
  expect(hud).toMatchObject({ locked: true, rumble: 67 })
})

it.each([
  [0.3, '<1 ms'],
  [17.6, '18 ms'],
  [0, null],
  [NaN, null],
  [null, null],
])('distinguishes a fast LAN ping from a missing measurement (%s)', (rtt, label) => {
  const hud = desktopGameHud({ ...base, stats: { rtt } })
  expect(hud.lines.slice(1)).toEqual(label ? [label] : [])
})

it('bounds chat, strips controls and ignores expired messages and private fields', () => {
  const messages = Array.from({ length: 8 }, (_, i) => ({
    name: 'Viewer',
    text: i + '\n' + 'x'.repeat(90),
    token: 'secret',
    expiresAt: Date.now() + (i === 6 ? -1000 : 8000),
  }))
  const hud = desktopGameHud({ ...base, broadcast: { messages }, quality: { rumble: false } })
  expect(hud.chat).toHaveLength(4)
  expect(hud.chat[0].text).toHaveLength(53)
  expect(hud.chat[0].text).not.toContain('\n')
  expect(JSON.stringify(hud)).not.toContain('secret')
  expect(hud.rumble).toBe(0)
})
