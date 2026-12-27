<template>
  <q-page class="statistics-page">
    <PlaybackStatistics :key="String(server)" :server="server" />
  </q-page>
</template>

<script setup>
import PlaybackStatistics from './PlaybackStatistics.vue'

defineProps({ server: Boolean })
</script>

<style scoped>
.statistics-page {
  padding: clamp(20px, 3vw, 46px) clamp(14px, 4vw, 72px) 60px;
  background: #000;
}
.statistics-page > * {
  max-width: 1240px;
  margin-inline: auto;
}
</style>
