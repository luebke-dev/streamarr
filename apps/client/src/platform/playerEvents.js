export const SHELL_EVENTS = [
  'player:started',
  'player:loaded',
  'player:state',
  'player:ended',
  'player:stopped',
  'player:error',
]

// A seek beyond the current transcoded playlist needs a new stream from the server.
export const ANDROID_PLAYER_EVENTS = [...SHELL_EVENTS, 'player:seek']
