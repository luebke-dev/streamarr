<template>
  <router-view v-slot="{ Component, route }">
    <EmptyLayout v-if="route.meta.localOnly" />
    <component :is="Component" v-else />
  </router-view>
</template>

<script setup>
import { watch } from 'vue'
import { useRoute } from 'vue-router'
import { useCouchMode } from 'src/composables/useCouchMode'
import EmptyLayout from 'src/layouts/EmptyLayout.vue'
import { useAuthStore } from 'src/stores/auth'
import { catalogScope } from 'src/composables/useApiResponseCache'
import { startMetadataSync } from 'src/services/localMetadata'

// Keep one reader alive across setup, sign-in, offline, admin and playback routes.
const route = useRoute()
const couch = useCouchMode()
watch(
  () => route.fullPath,
  () => couch.onRoute(route.fullPath),
  { immediate: true, flush: 'post' },
)

const auth = useAuthStore()
watch(
  () => auth.isLoggedIn && catalogScope(auth.user),
  (scope, _, cleanup) => {
    const stop = startMetadataSync(scope)
    if (stop) cleanup(stop)
  },
  { immediate: true, flush: 'sync' },
)
</script>
