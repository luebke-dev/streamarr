import { pingLabel } from './gameDiagnostics'

// Only display fields go to the local SDL window. Never relay chat to the host.
function line(parts) {
  const clean = parts
    .filter(Boolean)
    .join('   ·   ')
    .replace(/[\p{Cc}\p{Cf}]/gu, ' ')
    .trim()
  const chars = Array.from(clean)
  return chars.length > 53 ? chars.slice(0, 52).join('') + '…' : clean
}

export function desktopGameHud({
  title,
  clock,
  elapsed,
  stats,
  shown,
  broadcast,
  media,
  warning,
  locked,
  quality,
  hint,
  reconnecting = false,
  prompt = false,
  buttons = [],
}) {
  const live = broadcast?.status === 'live'
  const ping = pingLabel(stats?.rtt)
  const lines = [
    line([
      shown('gameClock') && clock,
      shown('gameClock') && elapsed,
      shown('gameIdentity') && title,
    ]),
    line([
      shown('fpsPing') && Number.isFinite(stats?.fps) && Math.round(stats.fps) + ' FPS',
      shown('fpsPing') && ping && ping + ' ms',
      shown('gameBitrate') && Number.isFinite(Number(stats?.mbps)) && stats.mbps + ' Mbit/s',
    ]),
    media?.title && line([media.title, media.detail]),
    live &&
      line([
        broadcast.paused ? broadcast.stateLabel : 'LIVE',
        broadcast.duration,
        broadcast.viewerLabel,
      ]),
    line([warning || hint]),
  ].filter(Boolean)
  const chat = (broadcast?.messages || [])
    .slice(-5)
    .map((entry) => ({
      text: line([entry.name + ': ' + entry.text]),
      expiresAt: Math.trunc(entry.expiresAt),
    }))
    .filter((entry) => Number.isSafeInteger(entry.expiresAt) && entry.expiresAt > Date.now())
  const strength = quality.rumbleStrength
  return {
    lines,
    buttons,
    devices: line([
      broadcast?.states?.mic === 'live' && 'MIC',
      broadcast?.states?.facecam === 'live' && 'CAM',
    ]),
    chat,
    locked,
    reconnecting,
    prompt,
    rumble:
      quality.rumble === false
        ? 0
        : Number.isFinite(strength)
          ? Math.min(100, Math.max(0, Math.round(strength)))
          : 100,
  }
}
