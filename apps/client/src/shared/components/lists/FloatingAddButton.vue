<template>
  <q-btn
    class="floating-add-button"
    round
    fab
    color="primary"
    icon="mdi-plus"
    :aria-label="label"
    :to="to"
    :disable="disable"
  >
    <q-tooltip>{{ label }}</q-tooltip>
  </q-btn>
</template>
<script setup>
defineProps({
  label: { type: String, required: true },
  to: { type: [String, Object], default: undefined },
  disable: Boolean,
})
</script>
<style scoped>
.floating-add-button {
  position: fixed;
  z-index: 20;
  right: calc(20px + env(safe-area-inset-right, 0px));
  bottom: calc(20px + env(safe-area-inset-bottom, 0px));
}
</style>
