<template>
  <q-page class="admin-config">
    <RunnerHosts
      ref="hosts"
      :show-defaults="$route.query.setup === 'playback'"
      @use-image="createProfile"
    />
  </q-page>
</template>

<script setup>
import { ref } from 'vue'
import { onBeforeRouteLeave, useRouter } from 'vue-router'
import { useQuasar } from 'quasar'
import { useI18n } from 'vue-i18n'
import RunnerHosts from 'src/features/admin/coordinator/RunnerHosts.vue'

const hosts = ref(null)
const router = useRouter()
const $q = useQuasar()
const { t } = useI18n()

function createProfile(image) {
  // Only the image reference crosses pages, never a private binding or its mounts.
  return router.push({
    path: '/admin/libraries/games',
    query: { section: 'runners' },
    state: { profileImage: image },
  })
}

onBeforeRouteLeave((to) => {
  if (to.meta.requiresAuth === false) return true
  if (hosts.value?.saving) return false
  if (!hosts.value?.hasChanges) return true
  return new Promise((resolve) => {
    $q.dialog({
      dark: true,
      title: t('hosts.discardTitle'),
      message: t('hosts.discardHint'),
      cancel: { label: t('common.cancel'), flat: true, noCaps: true },
      ok: { label: t('hosts.discard'), color: 'negative', noCaps: true },
    })
      .onOk(() => resolve(true))
      .onDismiss(() => resolve(false))
  })
})
</script>
