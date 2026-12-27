<template>
  <span class="library-bar" aria-hidden="true">
    <i
      v-for="part in parts"
      :key="part.key"
      :data-library="part.key"
      :style="{ flexGrow: part.value, backgroundColor: libraryColor(part.key) }"
    />
  </span>
</template>

<script setup>
import { libraryColor } from 'src/shared/utils/libraryColors'

defineProps({ parts: { type: Array, required: true } })
</script>

<style scoped>
.library-bar {
  display: flex;
  overflow: hidden;
  border-radius: inherit;
  height: 100%;
  width: 100%;
}
.library-bar:empty {
  background: var(--accent);
}
i {
  flex: 0 0 0;
  box-shadow: inset 0 0 0 1px #ffffff12;
}
</style>
