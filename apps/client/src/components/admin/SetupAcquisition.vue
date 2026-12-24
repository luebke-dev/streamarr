<template>
  <div>
    <IndexersPage embedded />
    <q-separator dark class="q-my-lg" />
    <DownloadersPage embedded />
    <q-separator dark class="q-my-lg" />
  </div>
</template>
<script setup>
import IndexersPage from 'src/pages/admin/IndexersPage.vue'
import DownloadersPage from 'src/pages/admin/DownloadersPage.vue'
</script>
