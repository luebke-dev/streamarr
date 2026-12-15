<template>
  <q-layout view="lHh Lpr lFf" :data-tv-shell="offline ? true : undefined">
    <q-page-container>
      <router-view />
    </q-page-container>
  </q-layout>
</template>

<script setup>
import { useRoute } from 'vue-router'
import { useCouchMode } from 'src/composables/useCouchMode'
const offline = useRoute().path.startsWith('/offline')
if (offline) useCouchMode()
</script>
