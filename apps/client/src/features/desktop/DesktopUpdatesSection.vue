<template>
  <q-card flat bordered class="update-card">
    <q-card-section class="row items-center no-wrap q-gutter-x-md">
      <img src="/icons/streamarr.svg" width="48" height="48" alt="" />
      <div class="col">
        <h2 class="text-h6 q-ma-none">Streamarr Desktop</h2>
        <span class="text-caption text-grey-5">{{
          t('desktopUpdates.installed', { version: updates.current })
        }}</span>
      </div>
    </q-card-section>
    <q-card-section v-if="updates.server" class="q-pt-none">
      <div class="text-body2">{{ t('desktopUpdates.recommended', updates.server) }}</div>
      <div :class="updates.belowMinimum ? 'text-warning' : 'text-grey-5'" class="text-caption">
        {{ t('desktopUpdates.minimum', updates.server) }}
      </div>
    </q-card-section>
    <q-separator />
    <q-card-section v-if="updates.flatpak">
      {{ t('desktopUpdates.flatpak') }}
    </q-card-section>
    <q-card-section v-else>
      <div class="row items-center justify-between q-gutter-sm">
        <div class="text-subtitle1">{{ t('desktopUpdates.channel') }}</div>
        <q-btn-toggle
          no-caps
          unelevated
          :model-value="updates.channel"
          :disable="updates.pending"
          color="grey-9"
          toggle-color="primary"
          :options="[
            { label: 'Stable', value: 'stable' },
            { label: 'Beta / RC', value: 'beta' },
          ]"
          @update:model-value="(value) => updates.preferences(value, updates.automatic)"
        />
      </div>
      <p class="text-body2 text-grey-5 q-mt-sm">{{ t('desktopUpdates.' + updates.channel) }}</p>
      <q-toggle
        :model-value="updates.automatic"
        :disable="updates.pending"
        :label="t('desktopUpdates.automatic')"
        @update:model-value="(value) => updates.preferences(updates.channel, value)"
      />
      <div class="text-caption text-grey-5">{{ t('desktopUpdates.approval') }}</div>
    </q-card-section>
    <q-separator v-if="!updates.flatpak" />
    <q-card-section v-if="!updates.flatpak">
      <div class="row items-center justify-between q-gutter-sm">
        <div class="col-grow update-result" role="status" aria-live="polite">
          {{ status }}
        </div>
        <q-btn
          v-if="updates.version"
          unelevated
          no-caps
          color="primary"
          icon="mdi-update"
          :disable="updates.blocked"
          :label="t('desktopUpdates.review')"
          @click="updates.confirm = true"
        />
        <q-btn
          v-else
          flat
          no-caps
          icon="mdi-refresh"
          :loading="updates.pending"
          :disable="!updates.connected || updates.playback"
          :label="t('desktopUpdates.check')"
          @click="updates.check()"
        />
      </div>
      <q-linear-progress
        v-if="updates.status === 'downloading'"
        class="q-mt-md"
        rounded
        :value="updates.progress / 100"
        :indeterminate="!updates.progress"
      />
    </q-card-section>
  </q-card>
</template>

<script setup>
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { useDesktopUpdates } from 'src/features/desktop/desktopUpdates'

const { t } = useI18n()
const updates = useDesktopUpdates()
const status = computed(() => {
  if (!updates.connected) return t('desktopUpdates.disconnected')
  if (updates.playback) return t('desktopUpdates.busy')
  if (updates.belowMinimum && updates.status === 'current') return t('desktopUpdates.required')
  let key = updates.status
  if (
    key === 'error' &&
    ['serverPolicy', 'unsupported', 'rateLimit', 'verification', 'busy', 'invalidRelease'].includes(
      updates.issue,
    )
  ) {
    key = updates.issue
  }
  return t('desktopUpdates.' + key, { version: updates.version, percent: updates.progress })
})
</script>

<style scoped>
.update-card {
  max-width: 760px;
  border-radius: 14px;
}
.update-result {
  flex-basis: 210px;
  font-size: 0.9rem;
}
</style>
