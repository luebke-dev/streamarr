<template>
  <q-expansion-item v-model="open" class="game-row" dense-toggle>
    <template #header>
      <q-item-section avatar>
        <PlaybackPreview :row="game" icon="mdi-controller" />
      </q-item-section>
      <q-item-section>
        <q-item-label class="ellipsis">{{ game.title }}</q-item-label>
        <q-item-label caption class="text-grey-5">
          <span v-if="stats" :class="quality === 'qualityGood' ? 'text-teal-4' : 'text-warning'"
            >{{ t('playPage.' + quality) }} ·
          </span>
          {{ game.user_name || game.user_id }} ·
          {{ game.devices ? tr('gameDevices') + ' ' + game.devices : t('common.parked') }}
          <template v-if="game.runner_name"> · {{ game.runner_name }}</template>
        </q-item-label>
        <q-item-label v-if="summary" caption class="text-grey-4">{{ summary }}</q-item-label>
      </q-item-section>
      <q-item-section v-if="game.duration_seconds != null" side class="text-grey-4">
        {{ formatTime(game.duration_seconds) }}
      </q-item-section>
    </template>
    <div class="debug q-px-md q-pb-md">
      <span v-if="stats"
        >{{ tr('latestSample') }} · {{ stats.client_kind }}
        {{ new Date(stats.sampled_at * 1000).toLocaleTimeString() }}</span
      >
      <span v-if="stats">{{ tr('gameLoss') }} {{ stats.loss.toFixed(2) }} %</span>
      <span v-if="game.capture">{{ tr('gameCapture') }} {{ game.capture }}</span>
      <span v-if="game.target_kbps"
        >{{ tr('startRate') }} {{ game.target_kbps / 1000 }} Mbit/s</span
      >
      <span v-if="game.input_idle_seconds >= 0"
        >{{ tr('gameIdle') }} {{ formatTime(game.input_idle_seconds) }}</span
      >
      <span v-if="resources?.cpu_percent != null"
        >CPU {{ resources.cpu_percent.toFixed(1) }} %</span
      >
      <span v-if="resources?.mem_used != null"
        >RAM {{ formatFileSize(resources.mem_used)
        }}<template v-if="resources.mem_limit">
          / {{ formatFileSize(resources.mem_limit) }}</template
        ></span
      >
      <span v-if="failed" class="text-warning">{{ tr('resourcesUnavailable') }}</span>
      <q-spinner v-else-if="!resources" />
      <code class="text-grey-5">{{ game.session_id }}</code>
      <slot />
    </div>
  </q-expansion-item>
</template>

<script setup>
import PlaybackPreview from './PlaybackPreview.vue'
import { gameHealth } from 'src/features/gaming/sessions/gamePreferences'
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { formatFileSize, formatTime } from 'src/shared/composables/useMediaFormatters'
import { gameContainerStats } from 'src/features/gaming/sessions/coordinatorService'

const props = defineProps({ game: { type: Object, required: true } })
const { t } = useI18n()
const tr = (key) => t('adminDashboard.' + key)
const open = ref(false)
const resources = ref(null)
const failed = ref(false)
const stats = computed(() => (props.game.devices ? props.game.stats : null))
const quality = computed(() => gameHealth({ ...stats.value, rtt: stats.value?.ping }))
const summary = computed(() => {
  const s = stats.value
  return s
    ? [
        s.resolution,
        s.codec,
        s.fps + ' FPS',
        s.mbps != null && s.mbps.toFixed(1) + ' Mbit/s',
        s.ping + ' ms',
      ]
        .filter(Boolean)
        .join(' · ')
    : ''
})

// Reuse the parent page's refresh cycle. Only expanded rows query the runtime.
watch([open, () => props.game], async ([expanded, game], _, onCleanup) => {
  if (!expanded) return
  let current = true
  onCleanup(() => {
    current = false
  })
  try {
    const data = await gameContainerStats(game.session_id)
    if (current) {
      resources.value = data
      failed.value = false
    }
  } catch {
    if (current) {
      resources.value = null
      failed.value = true
    }
  }
})
</script>

<style scoped>
.game-row {
  border-top: 1px solid #ffffff14;
  margin-top: 0;
}
.debug {
  display: flex;
  flex-wrap: wrap;
  gap: 6px 18px;
  font-size: 13px;
  overflow-wrap: anywhere;
}
</style>
