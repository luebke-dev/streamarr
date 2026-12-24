import { computed, inject, onBeforeUnmount, onMounted, provide, shallowRef } from 'vue'

const pageTitle = Symbol('pageTitle')

// Keep the localized route title until a page supplies more specific context.
// The page owns its data, so titles never require a second fetch.
export function providePageTitle(route) {
  const current = shallowRef(null)
  provide(pageTitle, current)
  // The library route constrains mediaType to the five localized navigation keys.
  return computed(
    () =>
      current.value?.() || route.meta.pageTitle || route.params?.mediaType?.toLowerCase() || 'home',
  )
}

export function usePageTitle(getKey) {
  const current = inject(pageTitle, null)
  if (!current) return
  onMounted(() => {
    current.value = getKey
  })
  onBeforeUnmount(() => {
    if (current.value === getKey) current.value = null
  })
}
