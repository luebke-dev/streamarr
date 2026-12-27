<template>
  <div ref="grid" :data-loaded="items.length" :style="padding">
    <!-- A size change in couch mode can affect one column without resizing the grid. -->
    <span ref="column" class="poster-column" aria-hidden="true" />
    <div
      v-for="row in visible"
      :key="row.start"
      class="poster-line"
      :style="{ gridTemplateColumns: row.tracks.join(' ') }"
      :class="{ 'poster-line--center': row.center }"
    >
      <slot
        v-for="(_, offset) in row.tracks"
        :key="row.start + offset"
        :item="items[row.start + offset]"
        :index="row.start + offset"
      />
    </div>
  </div>
</template>
<script setup>
import { scroll as scrollUtils } from 'quasar'
import { computed, onMounted, onBeforeUnmount, ref, shallowRef } from 'vue'
import { posterRows } from './posterRows'

const props = defineProps({
  items: { type: Array, required: true },
  cardType: { type: Function, required: true },
})
const grid = ref()
const column = ref()
const metrics = shallowRef(null)
const viewport = ref(0)
// The CSS breakpoints select the portrait width. A square takes the full
// poster height in both directions. Keep complete rows mounted at each edge.
const rows = computed(() => posterRows(props.items, props.cardType, metrics.value))
const range = computed((previous) => {
  const count = rows.value.length
  if (!count) return { start: 0, end: 0 }
  const { pitch, viewportHeight } = metrics.value
  const start = Math.max(0, Math.min(count - 1, Math.floor(viewport.value / pitch)) - 2)
  const end = Math.min(count, Math.max(0, Math.ceil((viewport.value + viewportHeight) / pitch)) + 2)
  if (previous?.start === start && previous.end === end) return previous
  return { start, end }
})
const padding = computed(() => {
  if (!metrics.value) return {}
  return {
    paddingTop: range.value.start * metrics.value.pitch + 'px',
    paddingBottom: (rows.value.length - range.value.end) * metrics.value.pitch + 'px',
  }
})
const visible = computed(() => rows.value.slice(range.value.start, range.value.end))
function scroll() {
  viewport.value = -grid.value.getBoundingClientRect().top
}
function measure() {
  const css = getComputedStyle(grid.value)
  const gap = parseFloat(css.columnGap) || 0
  const width = grid.value.getBoundingClientRect().width
  const height = Math.min(width, column.value.getBoundingClientRect().width * 1.5)
  if (!height) return
  metrics.value = {
    width,
    height,
    gap,
    pitch:
      height + parseFloat(css.getPropertyValue('--caption-height')) + (parseFloat(css.rowGap) || 0),
    viewportHeight: window.innerHeight,
  }
  scroll()
}
let observer
let scrollTarget
onMounted(() => {
  measure()
  observer = new ResizeObserver(measure)
  observer.observe(grid.value)
  observer.observe(column.value)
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
.results-grid {
  --caption-height: 70px;
  position: relative;
  overflow-anchor: none;
}
.poster-column {
  position: absolute;
  grid-column: 1 / 2;
  inset-inline: 0;
  height: 0;
  visibility: hidden;
}
.poster-line {
  display: grid;
  grid-column: 1 / -1;
  column-gap: inherit;
}
.poster-line--center {
  justify-content: center;
}
.poster-line :deep(.poster-caption) {
  height: var(--caption-height);
}
.poster-line :deep(.poster-card) {
  margin: 0;
}
</style>
