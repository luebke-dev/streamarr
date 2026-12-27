import { ref } from 'vue'
import { getPlatforms } from 'src/features/gaming/gameCatalog'
import { getGenres } from 'src/features/search/searchApi'
import { allLists } from 'src/features/library/lists/listApi'
import { logger } from 'src/shared/utils/logger'

export function useLayoutOptions() {
  const genreOptions = ref([])
  const listOptions = ref([])
  const platformOptions = ref([])
  let request
  const toOption = ({ id, name }) => ({ value: id, label: name })

  // Share the lookups across dialogs. An unavailable source must not empty other selectors.
  function loadReferenceData() {
    request ??= Promise.allSettled([getGenres(), allLists(), getPlatforms()]).then(
      ([genres, lists, platforms]) => {
        if (genres.status === 'fulfilled') genreOptions.value = genres.value.map(toOption)
        if (lists.status === 'fulfilled')
          listOptions.value = lists.value.map(({ guid, name }) => ({ value: guid, label: name }))
        if (platforms.status === 'fulfilled') platformOptions.value = platforms.value.map(toOption)
        for (const result of [genres, lists, platforms]) {
          if (result.status === 'rejected') {
            request = null
            logger.error('Failed to load layout options', result.reason)
          }
        }
      },
    )
    return request
  }

  return { genreOptions, listOptions, platformOptions, loadReferenceData }
}
