// Both players skip whole tracks, even when the previous button would rewind.
export function swipeStep({ evt, isFinal, distance, offset }) {
  if (
    !offset.x ||
    evt.type === 'touchcancel' ||
    (isFinal && (distance.x < 45 || distance.x < distance.y * 1.4))
  )
    return 0
  return offset.x < 0 ? 1 : -1
}

export function canSwipe(player, step) {
  if (!step || player.isLoading || !(player.currentTrack || player.requestedTrack)) return false
  return step > 0 ? player.hasNext : (player.hasPreviousTrack ?? player.hasPrevious)
}
