<template>
  <div class="q-mb-lg">
    <q-card flat bordered>
      <q-card-section>
        <div class="text-h6 q-mb-sm">
          <q-icon name="mdi-skip-forward" class="q-mr-sm" />
          {{ $t('settings.playback') }}
        </div>
        <div class="text-body2 text-grey-6 q-mb-lg">
          {{ $t('settings.playbackDescription') }}
        </div>
        <AndroidGamePush v-if="isAndroidApp()" media />

        <div class="q-gutter-md">
          <div v-for="field in skipFields" :key="field.key">
            <div class="text-subtitle2 q-mb-sm">
              <q-icon :name="field.icon" class="q-mr-xs" />
              {{ $t(field.labelKey) }}
            </div>
            <q-select
              :model-value="field.key === 'credits' ? creditsMode(prefs) : prefs.skip_intro_mode"
              :display-value="creditsMode(prefs) == null ? $t('settings.skipMixed') : undefined"
              :disable="updating"
              :options="skipModeOptions"
              option-value="value"
              option-label="label"
              emit-value
              map-options
              outlined
              dense
              :loading="updating"
              @update:model-value="save(field.key, $event)"
            />
          </div>
        </div>
        <section v-if="isAndroidApp() && owner && permitted" class="q-mt-lg">
          <q-toggle
            v-model="prefetch"
            :label="t('mediaDetail.nextDownload')"
            @update:model-value="savePreference"
          />
          <div v-if="prefetch" class="row q-col-gutter-md q-mt-xs">
            <q-select
              class="col-6"
              outlined
              dense
              :options="[1, 2, 3, 5]"
              v-model="options.count"
              :label="t('mediaDetail.downloadCount')"
              @update:model-value="saveOption('count', $event)"
            />
            <q-select
              class="col-6"
              outlined
              dense
              :options="[2, 5, 10, 20, 50]"
              v-model="options.gb"
              :label="t('mediaDetail.downloadSpace')"
              @update:model-value="saveOption('gb', $event)"
            />
            <q-toggle
              v-model="options.cleanup"
              :label="t('mediaDetail.downloadCleanup')"
              @update:model-value="saveOption('cleanup', $event ? 1 : 0)"
            />
          </div>
        </section>
      </q-card-section>
    </q-card>
  </div>
</template>

<script setup>
import AndroidGamePush from './AndroidGamePush.vue'
import { ref, computed, onMounted } from 'vue'
import { useI18n } from 'vue-i18n'
import { useAuthStore } from 'src/stores/auth'
import { creditsMode, withCreditsMode } from 'src/composables/skipPreferences'
import { logger } from 'src/utils/logger'

import { checkDownloads, offlineScope } from 'src/services/offlineLibrary'
import { isAndroidApp } from 'src/utils/desktopPlatform'
import { prefetchEnabled, downloadOptions } from 'src/composables/useNextDownload'

const owner = offlineScope()
const prefetch = ref(prefetchEnabled(owner))
const permitted = ref(false)
const options = ref(downloadOptions(owner))
function saveOption(name, value) {
  if (owner && owner === offlineScope())
    localStorage.setItem(owner + ':next-' + name, String(value))
}
function savePreference(value) {
  if (owner && owner === offlineScope())
    localStorage.setItem(owner + ':next-wifi', value ? '1' : '0')
}

onMounted(async () => {
  if (!isAndroidApp() || !owner) return
  permitted.value = (await checkDownloads()) && owner === offlineScope()
})

const { t } = useI18n()
const authStore = useAuthStore()

const updating = ref(true)
const prefs = ref({
  skip_intro_mode: 'button',
  skip_outro_mode: 'button',
  skip_credits_mode: 'button',
})

const skipModeOptions = computed(() => [
  { value: 'button', label: t('settings.skipModeButton') },
  { value: 'auto', label: t('settings.skipModeAuto') },
  { value: 'disabled', label: t('settings.skipModeDisabled') },
])

const skipFields = [
  { key: 'skip_intro_mode', icon: 'mdi-skip-next', labelKey: 'settings.skipIntro' },
  { key: 'credits', icon: 'mdi-movie-open', labelKey: 'settings.skipCredits' },
]

async function load() {
  try {
    const response = await authStore.fetchPlaybackPreferences()
    prefs.value = {
      skip_intro_mode: response.skip_intro_mode || 'button',
      skip_outro_mode: response.skip_outro_mode || 'button',
      skip_credits_mode: response.skip_credits_mode || 'button',
    }
  } catch (e) {
    // Fall back to defaults; not user-impacting but should be diagnosable
    logger.warn('Failed to load playback settings, using defaults', e)
  } finally {
    updating.value = false
  }
}

async function save(key, mode) {
  updating.value = true
  try {
    const updated =
      key === 'credits'
        ? withCreditsMode(prefs.value, mode)
        : { ...prefs.value, skip_intro_mode: mode }
    prefs.value = await authStore.updatePlaybackPreferences(updated)
  } catch (error) {
    logger.error('Failed to update playback preferences:', error)
  } finally {
    updating.value = false
  }
}

onMounted(load)
</script>
