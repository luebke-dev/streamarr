<template>
  <router-view />
</template>

<script setup>
import { watch } from 'vue'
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
