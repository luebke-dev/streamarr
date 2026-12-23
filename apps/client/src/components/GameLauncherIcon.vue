<template>
  <img v-if="icon" class="launcher-icon" :src="icon" alt="" />
  <q-icon v-else :name="symbols[launcher] || 'mdi-rocket-launch-outline'" aria-hidden="true" />
</template>

<script setup>
import { computed } from 'vue'

const props = defineProps({ launcher: { type: String, required: true } })
const symbols = {
  prismlauncher: 'mdi-cube-outline',
  'es-de': 'mdi-view-carousel-outline',
  pegasus: 'mdi-feather',
}
const icon = computed(() => {
  const key = props.launcher
  if (!/^[a-z0-9-]+$/.test(key) || symbols[key]) return null
  return `/icons/launchers/${key}.svg`
})
</script>

<style scoped>
.launcher-icon {
  width: 1em;
  height: 1em;
  object-fit: contain;
  filter: brightness(0) invert(1);
}
</style>
