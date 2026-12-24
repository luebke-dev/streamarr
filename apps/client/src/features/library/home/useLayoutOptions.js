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

  // Inline editing can be opened while the toolbar is already loading choices.
  function loadReferenceData() {
    request ??= Promise.all([getGenres(), allLists(), getPlatforms()])
      .then(([genres, lists, platforms]) => {
        genreOptions.value = genres.map(toOption)
        listOptions.value = lists.map(({ guid, name }) => ({ value: guid, label: name }))
        platformOptions.value = platforms.map(toOption)
      })
      .catch((error) => {
        request = null
        logger.error('Failed to load layout options', error)
      })
    return request
  }

  return { genreOptions, listOptions, platformOptions, loadReferenceData }
}
