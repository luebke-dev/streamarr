<template>
  <div>
    <IndexersPage embedded />
    <q-separator dark class="q-my-lg" />
    <DownloadersPage embedded />
    <q-separator dark class="q-my-lg" />
  </div>
</template>
<script setup>
import IndexersPage from 'src/features/admin/acquisition/indexers/IndexersPage.vue'
import DownloadersPage from 'src/features/admin/acquisition/downloaders/DownloadersPage.vue'
</script>
