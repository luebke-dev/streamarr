<template>
  <router-view v-slot="{ Component, route }">
    <EmptyLayout v-if="route.meta.localOnly" />
    <component :is="Component" v-else />
  </router-view>
  <DesktopUpdatePrompt v-if="desktop" />
  <ControllerKeyboard
    v-if="couch.keyboard.value"
    :request="couch.keyboard.value"
    @close="couch.keyboard.value = null"
  />
  <ControllerHints v-if="couch.hints.value" :hints="couch.hints.value" />
</template>

<script setup>
import { defineAsyncComponent, watch } from 'vue'
import { isDesktopApp } from 'src/platform/runtime'
import { useRoute } from 'vue-router'
import { useCouchMode } from 'src/shared/navigation/useCouchMode'
import ControllerKeyboard from 'src/shared/navigation/ControllerKeyboard.vue'
import ControllerHints from 'src/shared/navigation/ControllerHints.vue'
import EmptyLayout from 'src/layouts/EmptyLayout.vue'
import { useAuthStore } from 'src/shared/session/auth'
import { useAppearanceStore } from 'src/features/account/appearance/appearance'
import { catalogScope } from 'src/shared/api/cachedRequests'
import { startMetadataSync } from 'src/features/downloads/localMetadata'

const desktop = isDesktopApp()
const DesktopUpdatePrompt = defineAsyncComponent(
  () => import('src/features/desktop/DesktopUpdatePrompt.vue'),
)

// Keep one reader alive across setup, sign-in, offline, admin and playback routes.
const route = useRoute()
const couch = useCouchMode()
watch(
  () => route.fullPath,
  () => couch.onRoute(route.fullPath),
  { immediate: true, flush: 'post' },
)

const auth = useAuthStore()
const appearance = useAppearanceStore()
watch(
  () => auth.isLoggedIn && catalogScope(auth.user),
  (scope, _, cleanup) => {
    if (scope) cleanup(appearance.connect())
    const stop = startMetadataSync(scope)
    if (stop) cleanup(stop)
  },
  { immediate: true, flush: 'sync' },
)
</script>
