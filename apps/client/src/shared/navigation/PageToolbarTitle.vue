<template>
  <q-toolbar-title class="toolbar-heading">
    <router-link to="/" class="home-link" :aria-label="homeLabel" :title="homeLabel">
      <img src="/icons/streamarr.svg" width="32" height="32" alt="" />
    </router-link>
    <component :is="heading ? 'h1' : 'span'" class="page-title" :title="title">
      {{ title }}
    </component>
  </q-toolbar-title>
</template>

<script setup>
defineProps({
  title: { type: String, required: true },
  homeLabel: { type: String, required: true },
  heading: { type: Boolean, default: true },
})
</script>

<style scoped>
.toolbar-heading {
  display: flex;
  flex-wrap: nowrap;
  align-items: center;
  min-width: 0;
  gap: 10px;
  padding: 0;
}
.home-link {
  display: flex;
  flex-shrink: 0;
  align-items: center;
  color: inherit;
  text-decoration: none;
}
.page-title {
  min-width: 0;
  margin: 0;
  color: inherit;
  font: inherit;
  font-size: 19px;
  line-height: 1.25;
  letter-spacing: -0.02em;
  font-weight: 650;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
@media (max-width: 600px) {
  .toolbar-heading {
    gap: 6px;
  }
  .page-title {
    font-size: 16px;
  }
  .home-link img {
    width: 26px;
    height: 26px;
  }
}
</style>
