export const gameCommands = ['play_game', 'park_game', 'game_media']
export const gameResolutions = ['1280x720', '1920x1080', '2560x1440', '3840x2160', '5120x1440']
export function gameResolutionValues({ desktop = false, android = false } = {}) {
  const sizes = [...gameResolutions]
  if (desktop) sizes.splice(3, 0, '2560x1600', '3440x1440')
  return ['auto', ...(android ? [] : ['side-by-side']), ...sizes]
}
