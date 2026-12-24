<template>
  <header class="settings-heading">
    <p>{{ description }}</p>
    <slot />
  </header>
</template>

<script setup>
defineProps({ description: { type: String, required: true } })
</script>

<style scoped>
.settings-heading {
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: 16px;
  margin-bottom: 22px;
}
p {
  margin: 0;
  flex: 1 1 260px;
  min-width: 0;
  color: var(--muted);
  line-height: 1.5;
}
</style>
