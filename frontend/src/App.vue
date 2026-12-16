<template>
  <router-view v-slot="{ Component, route }">
    <EmptyLayout v-if="route.meta.localOnly" />
    <component :is="Component" v-else />
  </router-view>
</template>

<script setup>
import { watch } from 'vue'
import EmptyLayout from 'src/layouts/EmptyLayout.vue'
import { useAuthStore } from 'src/stores/auth'
import { catalogScope } from 'src/composables/useApiResponseCache'
import { startMetadataSync } from 'src/services/localMetadata'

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
