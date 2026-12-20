<template>
  <header class="settings-heading">
    <div>
      <h2>{{ title }}</h2>
      <p v-if="description">{{ description }}</p>
    </div>
    <slot />
  </header>
</template>

<script setup>
defineProps({ title: { type: String, required: true }, description: String })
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
h2 {
  margin: 0;
  font-size: clamp(23px, 2.2vw, 28px);
  font-weight: 700;
  line-height: 1.2;
  letter-spacing: -0.02em;
}
p {
  margin: 7px 0 0;
  color: var(--muted);
  line-height: 1.5;
}
</style>
