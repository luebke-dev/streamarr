<template>
  <div ref="grid" :data-loaded="items.length" :style="padding">
    <slot v-for="entry in visible" :key="entry.index" v-bind="entry" />
  </div>
</template>
<script setup>
import { scroll as scrollUtils } from 'quasar'
import { computed, onMounted, onBeforeUnmount, ref, shallowRef } from 'vue'
const props = defineProps({
  items: { type: Array, required: true },
  cardType: { type: Function, required: true },
})
const grid = ref()
const metrics = shallowRef(null)
const viewport = ref(0)
// CSS owns the breakpoints. Each row is as tall as its tallest cover plus
// a fixed three-line caption, including rows mixing albums and movies.
const rows = computed(() => {
  if (!metrics.value) return []
  const { columns, width, gap, caption } = metrics.value
  let top = 0
  const result = []
  for (let i = 0; i < props.items.length; i += columns) {
    const square = props.items
      .slice(i, i + columns)
      .every((item) => ['music', 'artist', 'album', 'song'].includes(props.cardType(item)))
    const height = width * (square ? 1 : 1.5) + caption
    result.push({ start: i, top, bottom: top + height })
    top += height + gap
  }
  return result
})
const range = computed((previous) => {
  const list = rows.value
  // CSS auto-fill exposes the tracks even on an empty grid. Measure in
  // onMounted before painting instead of mounting 24 speculative cards.
  if (!list.length) return { start: 0, end: 0 }
  const index = list.findIndex((row) => row.bottom >= viewport.value)
  const first = Math.max(0, (index < 0 ? list.length : index) - 2)
  const after = list.findIndex((row) => row.top > viewport.value + metrics.value.height)
  const last = after < 0 ? list.length - 1 : Math.min(list.length - 1, after + 1)
  const next = {
    start: list[first].start,
    end: list[last].start + metrics.value.columns,
    top: list[first].top,
    bottom: list.at(-1).bottom - list[last].bottom,
  }
  return previous && Object.keys(next).every((key) => previous[key] === next[key]) ? previous : next
})
const padding = computed(() => ({
  paddingTop: (range.value.top || 0) + 'px',
  paddingBottom: (range.value.bottom || 0) + 'px',
}))
const visible = computed(() =>
  props.items
    .slice(range.value.start, range.value.end)
    .map((item, i) => ({ item, index: range.value.start + i })),
)
function scroll() {
  viewport.value = -grid.value.getBoundingClientRect().top
}
function measure() {
  const css = getComputedStyle(grid.value)
  const tracks = css.gridTemplateColumns.split(' ')
  metrics.value = {
    columns: tracks.length,
    width: parseFloat(tracks[0]) || grid.value.clientWidth,
    gap: parseFloat(css.rowGap) || 0,
    caption: parseFloat(css.getPropertyValue('--caption-height')),
    height: window.innerHeight,
  }
  scroll()
}
let observer
let scrollTarget
onMounted(() => {
  measure()
  observer = new ResizeObserver(measure)
  observer.observe(grid.value)
  scrollTarget = scrollUtils.getScrollTarget(grid.value)
  scrollTarget.addEventListener('scroll', scroll, { passive: true })
  window.addEventListener('resize', measure)
})
onBeforeUnmount(() => {
  observer?.disconnect()
  scrollTarget?.removeEventListener('scroll', scroll)
  window.removeEventListener('resize', measure)
})
</script>
<style scoped>
div {
  --caption-height: 70px;
  overflow-anchor: none;
}
div :deep(.poster-caption) {
  height: var(--caption-height);
}
div :deep(.poster-card) {
  margin: 0;
}
</style>
