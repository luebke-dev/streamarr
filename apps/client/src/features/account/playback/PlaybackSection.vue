<template>
  <div class="q-mb-lg">
    <q-card flat bordered>
      <q-card-section>
        <div class="q-gutter-md">
          <PlaybackSkipFields :prefs="prefs" :busy="updating" @change="save" />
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
import { ref, onMounted } from 'vue'
import { useI18n } from 'vue-i18n'
import { useAuthStore } from 'src/shared/session/auth'
import PlaybackSkipFields from 'src/features/playback/markers/PlaybackSkipFields.vue'
import { logger } from 'src/shared/utils/logger'

import { checkDownloads, offlineScope } from 'src/features/downloads/offlineLibrary'
import { isAndroidApp } from 'src/platform/runtime'
import { prefetchEnabled, downloadOptions } from 'src/features/downloads/useNextDownload'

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

async function save(updated) {
  updating.value = true
  try {
    prefs.value = await authStore.updatePlaybackPreferences(updated)
  } catch (error) {
    logger.error('Failed to update playback preferences:', error)
  } finally {
    updating.value = false
  }
}

onMounted(load)
</script>
