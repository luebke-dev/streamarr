<template>
  <q-item tag="label" class="q-px-none q-mb-md">
    <q-item-section avatar><q-icon name="mdi-bell-outline" /></q-item-section>
    <q-item-section>
      <q-item-label>{{ t('settings.gamePush') }}</q-item-label>
      <q-item-label caption>{{
        t(firebase ? 'settings.pushFirebase' : 'settings.pushDirect')
      }}</q-item-label>
      <q-item-label v-if="gamePushEnabled" caption aria-live="polite">
        {{ t(status) }}
      </q-item-label>
    </q-item-section>
    <q-item-section side>
      <q-toggle
        :model-value="gamePushEnabled"
        :aria-label="t('settings.gamePush')"
        @update:model-value="setGamePush"
      />
    </q-item-section>
  </q-item>
</template>

<script setup>
import { ref, onMounted, onBeforeUnmount } from 'vue'
import { useI18n } from 'vue-i18n'
import { gamePushEnabled, setGamePush } from 'src/services/gameSessions'

const { t } = useI18n()
const firebase = ref(false)
const status = ref('settings.pushWaiting')
let timer
async function update() {
  const player = window.Capacitor?.Plugins?.StreamarrPlayer
  try {
    const info = await player.gamePushStatus()
    firebase.value = info.transport === 'firebase'
    if (!info.allowed) status.value = 'settings.pushNoPermission'
    else if (!info.ready) status.value = 'settings.pushFallback'
    else if (info.connected) status.value = 'settings.pushReady'
    else status.value = 'settings.pushWaiting'
  } catch {
    status.value = 'settings.pushFallback'
  }
}
onMounted(() => {
  update()
  timer = setInterval(update, 5000)
})
onBeforeUnmount(() => clearInterval(timer))
</script>
