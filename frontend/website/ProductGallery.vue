<template>
  <div class="gallery" @keydown.left.prevent="advance(-1)" @keydown.right.prevent="advance(1)">
    <a
      class="gallery-screen"
      :href="'/assets/screenshots/' + shot[0] + '.jpg'"
      @click.exact.prevent="viewer.show()"
      v-touch-swipe.horizontal="swipe"
    >
      <img
        :src="'/assets/screenshots/previews/' + shot[0] + '-800.webp'"
        :srcset="
          shot[0] === 'rdr-android-pip'
            ? '/assets/screenshots/previews/rdr-android-pip-1600.webp 1600w, /assets/screenshots/previews/rdr-android-pip-800.webp 800w'
            : undefined
        "
        loading="lazy"
        :alt="shot[3]"
      />
    </a>
    <div class="gallery-options" role="group" :aria-label="name + ' screenshots'">
      <a
        v-for="([file, title, caption], i) in shots"
        :key="file"
        :href="'/assets/screenshots/' + file + '.jpg'"
        :data-slide="file"
        :aria-current="i === index ? 'true' : undefined"
        @click.exact.prevent="index = i"
      >
        <img :src="'/assets/screenshots/previews/' + file + '-320.webp'" alt="" loading="lazy" />
        <span
          >{{ title }}<small>{{ caption }}</small></span
        >
      </a>
    </div>
  </div>
  <div class="gallery-info">
    <small aria-live="polite">{{ shot[2] }}</small>
    <span>{{
      shot[0].startsWith('rdr-')
        ? 'Google Pixel · Experimental Android client'
        : name === 'Gaming'
          ? 'Browser game library'
          : 'Streamarr web client · Sample library'
    }}</span>
    <a class="link" :href="guide">{{ label }} →</a>
  </div>
  <Viewer ref="viewer" :shot="shot" :index="index" :count="shots.length" @advance="advance" />
</template>
<script setup>
import { computed, ref } from 'vue'
import Viewer from './ProductViewer.vue'
const props = defineProps({ shots: Array, name: String, label: String, guide: String })
const viewer = ref(null)
const index = ref(0)
const shot = computed(() => props.shots[index.value])
function advance(delta) {
  index.value = (index.value + delta + props.shots.length) % props.shots.length
}
function swipe({ direction }) {
  advance(direction === 'left' ? 1 : -1)
}
defineExpose({
  select(file) {
    index.value = Math.max(
      0,
      props.shots.findIndex((s) => s[0] === file),
    )
  },
})
</script>
