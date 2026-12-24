export const SHELL_EVENTS = [
  'player:started',
  'player:loaded',
  'player:state',
  'player:ended',
  'player:stopped',
  'player:error',
]

// Media3 also reports actions from the native player controls.
export const ANDROID_PLAYER_EVENTS = [
  ...SHELL_EVENTS,
  'player:seek',
  'player:party',
  'player:action',
  'player:back',
]
