<template>
  <transition name="skip-fade">
    <q-btn
      :label="label"
      outline
      color="white"
      no-caps
      size="md"
      class="skip-overlay"
      icon-right="mdi-skip-next"
      @click="$emit('skip')"
    />
  </transition>
</template>

<script setup>
defineProps({ label: { type: String, required: true } })
defineEmits(['skip'])
</script>

<style scoped>
.skip-overlay {
  position: absolute;
  bottom: 108px;
  right: var(--gutter);
  z-index: 2;
  pointer-events: auto;
  backdrop-filter: blur(8px);
  background: rgba(0, 0, 0, 0.4) !important;
  border: 1px solid rgba(255, 255, 255, 0.5);
}
@media (max-width: 720px) and (min-height: 421px) {
  .skip-overlay {
    bottom: 132px;
  }
}
.skip-fade-enter-active,
.skip-fade-leave-active {
  transition:
    opacity 0.3s ease,
    transform 0.3s ease;
}
.skip-fade-enter-from,
.skip-fade-leave-to {
  opacity: 0;
  transform: translateX(20px);
}
</style>
