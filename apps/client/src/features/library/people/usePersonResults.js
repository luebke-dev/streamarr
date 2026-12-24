import { ref, watch } from 'vue'
import { api } from 'src/shared/api/client'

export function usePersonResults(query, filtered) {
  const people = ref([])
  watch(
    [query, filtered],
    ([value, restricted], _, cleanup) => {
      people.value = []
      const q = value?.trim()
      if (restricted || !q || q.length < 2) return
      const request = new AbortController()
      cleanup(() => request.abort())
      api
        .get('/api/persons', { params: { q, limit: 8 }, signal: request.signal })
        .then(({ data }) => {
          if (!request.signal.aborted && Array.isArray(data)) people.value = data
        })
        .catch(() => {}) // A failed supplemental search must not hide media results.
    },
    { immediate: true },
  )
  return people
}
