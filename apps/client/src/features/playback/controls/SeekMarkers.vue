<template>
  <span
    v-if="duration > 0 && (regions.length || ticks.length)"
    class="seek-markers"
    aria-hidden="true"
  >
    <span
      v-for="(region, i) in regions"
      :key="i"
      :class="region.type"
      :style="{ left: percent(region.start), width: percent(region.end - region.start) }"
    />
    <span
      v-for="tick in ticks"
      :key="'chapter-' + tick"
      class="chapter"
      :style="{ left: percent(tick) }"
    />
  </span>
</template>
<script setup>
const props = defineProps({ duration: Number, ticks: Array, regions: Array })
const percent = (seconds) => (100 * seconds) / props.duration + '%'
</script>
<style scoped>
.seek-markers {
  position: absolute;
  inset: 0;
  pointer-events: none;
}
.seek-markers > span {
  position: absolute;
  top: 50%;
  height: 7px;
  transform: translateY(-50%);
  border-radius: 2px;
  background: #c4a0ff;
  box-shadow: 0 0 0 1px #080f1c99;
}
.seek-markers .intro {
  background: #ffc15a;
}
.seek-markers .credits {
  background: #67dcc9;
}
.seek-markers .chapter {
  width: 2px;
  height: 11px;
  background: white;
  transform: translate(-50%, -50%);
}
</style>
