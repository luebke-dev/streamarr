// The same env overlay travels through the existing game/profile resolver.
// Resource fields are consumed by the backend, not forwarded to the container.
export const limits = [
  ['STREAMARR_CPU_MILLIS', 'cpu', 250, 256000, 1000],
  ['STREAMARR_MEMORY_MB', 'memory', 512, 1048576, 1],
  ['STREAMARR_MAX_FPS', 'fps', 15, 120, 1],
  ['STREAMARR_MAX_KBPS', 'bitrate', 500, 150000, 1000],
]

export function bindingFields(launcher, runner) {
  if (launcher === 'steam') return 'steam'
  if (['epic', 'gog', 'amazon'].includes(launcher)) return 'store-wine'
  return runner === 'wine' ? 'launcher-wine' : 'launcher-linux'
}

export function wineName(version) {
  if (!version || version === 'bundled') return 'Wine'
  return version.endsWith('-staging') ? 'Wine Staging ' + version.slice(0, -8) : 'Wine ' + version
}

export function validImage(value) {
  const image = String(value || '').trim()
  return (
    !image ||
    (image.length <= 255 &&
      !/^[-/:]/.test(image) &&
      !image.endsWith('/') &&
      !image.includes('//') &&
      !image.includes('..') &&
      /^[A-Za-z0-9._/:@-]+$/.test(image))
  )
}

export function runnerFields(kind, profile, env = {}) {
  const keys = new Set(limits.map(([key]) => key))
  if (profile !== 'gow-app') return keys
  const type = (kind || '').toLowerCase()
  if (type.includes('steam')) keys.add('STEAM_STARTUP_FLAGS')
  if (type === 'steam') keys.add('STREAMARR_GE_PROTON')
  if (['linux', 'proton-game', 'steam'].includes(type)) keys.add('STREAMARR_PROTON_VERSION')
  if (type.includes('wine')) keys.add('STREAMARR_WINE_VERSION')
  if (['linux-game', 'proton-game', 'wine-game'].includes(type)) {
    keys.add('GAME_WORKING_DIR')
    if (type !== 'linux-game') keys.add('STREAMARR_GAME_WORKSPACE')
  }
  if (['linux', 'linux-game', 'proton-game'].includes(type)) {
    keys.add('GAME_EXE')
    keys.add('GAME_ARGS')
  }
  if (type === 'launcher-wine') keys.add('GAME_ARGS')
  if (/wine/.test(type)) {
    for (const key of [
      'DXVK_FRAME_RATE',
      'DXVK_ENABLE_NVAPI',
      'WINEDLLOVERRIDES',
      'WINEESYNC',
      'WINEFSYNC',
      'STREAMARR_SKIP_DXVK',
      'STREAMARR_SKIP_VKD3D',
    ])
      keys.add(key)
    if (type === 'wine' || type === 'wine-game') {
      for (const key of ['GAME_EXE', 'GAME_ARGS', 'WINEPREFIX']) keys.add(key)
    }
  }
  if (/retro/.test(type)) {
    for (const key of ['RETRO_CORE', 'RETROARCH_ARGS', 'RETRO_N64_VULKAN']) keys.add(key)
  }
  for (const key of [
    'GAME_EXE',
    'GAME_ARGS',
    'WINEPREFIX',
    'STEAM_STARTUP_FLAGS',
    'GAMESCOPE_ARGS',
  ]) {
    if (key in env) keys.add(key)
  }
  return keys
}

// GE-Proton is an execution choice for the official Linux runner. Only the
// existing profile reference and the game's overrides are persisted.
export function gameKinds(row) {
  if (row?.kind === 'linux' && row.is_builtin && !row.launcher) {
    return row.manifest?.proton_versions?.length ? ['linux-game', 'proton-game'] : ['linux-game']
  }
  if (row?.kind === 'wine' && row.is_builtin && !row.launcher) return ['wine-game']
  return [row?.kind]
}

export function gameRuntimeEnv(env, kind, inherited = {}) {
  const next = { ...env }
  if (!['wine-game', 'launcher-wine', 'store-wine'].includes(kind)) {
    delete next.STREAMARR_WINE_VERSION
  }
  if (kind === 'proton-game') next.STREAMARR_GE_PROTON = '1'
  else {
    delete next.STREAMARR_GE_PROTON
    delete next.STREAMARR_PROTON_VERSION
    if (kind === 'linux-game' && inherited.STREAMARR_GE_PROTON === '1') {
      next.STREAMARR_GE_PROTON = '0'
    }
  }
  if (!['proton-game', 'wine-game'].includes(kind)) delete next.STREAMARR_GAME_WORKSPACE
  return next
}

export function validLimits(env) {
  return limits.every(
    ([key, , min, max]) =>
      !(key in env) ||
      (/^\d{1,7}$/.test(env[key]) && Number(env[key]) >= min && Number(env[key]) <= max),
  )
}

export function setOption(env, key, value, scale = 1) {
  const next = { ...env }
  if (value == null || value === '') delete next[key]
  else next[key] = scale === 1 ? String(value) : String(Math.round(Number(value) * scale))
  return next
}

export function imageRepository(ref) {
  return String(ref || '')
    .split('@')[0]
    .replace(/:[^/]+$/, '')
}

// Reuse only the built-in launch defaults for a different tag of the same image.
export function imageDefaults(image, profiles) {
  const matches = profiles.filter(
    (row) =>
      row.is_builtin &&
      !row.launcher &&
      row.docker_image &&
      imageRepository(row.docker_image) === imageRepository(image),
  )
  if (matches.length !== 1) return {}
  const { kind, runtime_profile, state_scope } = matches[0]
  return { kind, runtime_profile, state_scope }
}
