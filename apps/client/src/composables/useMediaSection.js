import { getItemType, getMediaImageUrl, formatYear } from 'src/composables/useMediaFormatters'

export function useMediaSection() {
  function getPosterUrl(item) {
    return getMediaImageUrl(item, { preferBackdrop: false })
  }

  function getItemSubtitle(item) {
    const date = item.release_date || item.first_air_date
    return date ? formatYear(date) : ''
  }

  return { getItemType, getPosterUrl, getItemSubtitle }
}
