<template>
  <q-page v-if="!wizard" class="flex flex-center">
    <q-banner v-if="error" role="alert" class="bg-negative text-white">
      {{ error }}
      <q-btn flat icon="mdi-refresh" :aria-label="t('setupGuide.retry')" @click="load" />
    </q-banner>
    <q-spinner v-else size="32px" />
  </q-page>
  <SetupFrame v-else admin :step="step">
    <q-banner
      v-if="error && step === 'finish'"
      role="alert"
      class="bg-negative text-white rounded-borders"
      >{{ error }}
      <q-btn flat icon="mdi-refresh" :aria-label="t('setupGuide.retry')" @click="finish" />
    </q-banner>
    <div>
      <p class="text-grey-5">{{ t('setupGuide.' + step + 'Text') }}</p>
      <template v-if="step === 'libraries' || step === 'finish'">
        <q-list dark separator>
          <q-item
            v-for="row in step === 'libraries' ? choices : libraries"
            :key="row.guid"
            class="q-px-none"
            :clickable="step === 'libraries'"
            @click="step === 'libraries' && editLibrary(row)"
          >
            <q-item-section avatar>
              <q-icon
                :name="row.enabled ? 'mdi-folder-check' : 'mdi-folder-outline'"
                :color="row.enabled ? 'positive' : 'grey-6'"
              />
            </q-item-section>
            <q-item-section>
              <q-item-label>{{ t(row.type.toLowerCase()) }}</q-item-label>
              <q-item-label caption class="text-grey-5" style="overflow-wrap: anywhere">{{
                row.path
              }}</q-item-label>
            </q-item-section>
            <q-item-section v-if="step === 'libraries'" side>
              <div class="row items-center">
                {{ t(row.enabled ? 'adminLibrary.enabled' : 'adminLibrary.disabled') }}
                <q-icon name="mdi-pencil-outline" size="sm" />
              </div>
            </q-item-section>
          </q-item>
        </q-list>
        <template v-if="step === 'libraries'">
          <q-dialog
            v-model="editorOpen"
            :persistent="savingLibrary"
            aria-labelledby="library-title"
          >
            <q-card v-if="draft" dark class="library-editor form-on-dark q-pa-lg">
              <q-form @submit="saveLibrary">
                <h3 id="library-title" class="text-h6 q-ma-none">
                  {{ t(draft.row.type.toLowerCase()) }}
                </h3>
                <q-toggle
                  dark
                  v-model="draft.enabled"
                  :label="t('adminLibrary.enabled')"
                  color="positive"
                  class="q-my-md"
                />
                <q-input
                  dark
                  outlined
                  v-model.trim="draft.path"
                  :label="t('adminLibrary.libraryPath')"
                  :hint="t('adminLibrary.libraryPathHint')"
                  hide-bottom-space
                  lazy-rules
                  :rules="[validLibraryPath]"
                >
                  <template #prepend><q-icon name="mdi-folder-outline" /></template>
                </q-input>
                <p v-if="libraryError" class="text-negative q-mt-md" role="alert">
                  {{ libraryError }}
                </p>
                <div class="row justify-end q-gutter-sm q-mt-lg">
                  <q-btn
                    flat
                    no-caps
                    :disable="savingLibrary"
                    :label="t('common.cancel')"
                    @click="editorOpen = false"
                  />
                  <q-btn
                    unelevated
                    no-caps
                    type="submit"
                    color="primary"
                    :loading="savingLibrary"
                    :label="t('common.save')"
                  />
                </div>
              </q-form>
            </q-card>
          </q-dialog>
          <p v-if="!libraries.length" class="q-mt-md">{{ t('setupGuide.folderHint') }}</p>
          <q-btn
            v-if="libraries.length"
            class="q-mt-lg"
            unelevated
            no-caps
            color="primary"
            icon="mdi-play-circle-outline"
            :label="t('setupGuide.quickStart')"
            to="/admin/setup?step=finish"
          />
        </template>
        <template v-else>
          <q-banner v-if="!libraries.length" class="q-mb-md rounded-borders">
            {{ t('setupGuide.noLibraries') }}
            <template #action
              ><q-btn
                flat
                no-caps
                :label="t('setupGuide.libraries')"
                to="/admin/setup?step=libraries"
            /></template>
          </q-banner>
          <p>{{ t('setupGuide.providers') }} · {{ providers || '—' }}</p>
          <p>{{ t('setupGuide.network') }} · {{ savedUrl || '—' }}</p>
          <q-checkbox v-if="libraries.length" dark v-model="scan" :label="t('setupGuide.scan')" />
        </template>
      </template>
      <template v-if="step === 'metadata'">
        <p v-if="providers">{{ providers }}</p>
        <q-btn
          outline
          no-caps
          icon="mdi-image-multiple"
          :label="t('setupGuide.providers')"
          to="/admin/metadata?setup=metadata"
        />
      </template>
      <template v-if="step === 'playback'">
        <div class="q-mb-lg">
          <q-banner v-if="playbackFailed" role="alert" class="bg-negative text-white">
            {{ t('setupGuide.playbackFailed') }}
            <template #action>
              <q-btn flat no-caps :label="t('setupGuide.retry')" @click="loadPlayback" />
            </template>
          </q-banner>
          <q-toggle
            dark
            v-else-if="transcoding !== null"
            :model-value="transcoding"
            :disable="busy || (!transcoding && !checks.graphics?.video_ready)"
            :label="t('transcoding.enable')"
            @update:model-value="toggleTranscoding"
          />
          <q-spinner v-else size="24px" />
          <p v-if="!checks.graphics?.video_ready" class="text-grey-5">
            {{ t('setupGuide.media_runnerHint') }}
          </p>
        </div>
        <q-btn
          outline
          no-caps
          icon="mdi-video"
          :label="t('setupGuide.playback')"
          to="/admin/coordinator?setup=playback"
        />
      </template>
      <template v-if="step === 'extensions'">
        <SetupAcquisition />
        <div class="q-gutter-sm">
          <q-btn
            outline
            no-caps
            icon="mdi-gamepad-variant"
            label="Coordinator"
            to="/admin/coordinator?setup=extensions"
          />
        </div>
      </template>
      <LinkSettings v-if="step === 'link'" in-setup />
      <template v-if="step === 'network'">
        <q-input
          ref="addressField"
          class="q-mb-md"
          dark
          outlined
          hide-bottom-space
          v-model.trim="url"
          label="URL"
          placeholder="https://streamarr.example.org"
          :readonly="busy"
          :error="invalidUrl || saveFailed"
          :error-message="t(invalidUrl ? 'setupGuide.invalidUrl' : 'setupGuide.addressFailed')"
          @update:model-value="saveFailed = false"
        />
        <q-btn
          outline
          no-caps
          icon="mdi-content-save"
          :disable="invalidUrl || validUrl === savedUrl"
          :loading="busy"
          :label="t('common.save')"
          @click="saveAddress(true)"
        />
        <q-btn
          v-if="url !== savedUrl"
          flat
          no-caps
          :disable="busy"
          :label="t('common.cancel')"
          @click="resetAddress"
        />
      </template>
      <q-separator class="q-my-lg" />
      <div class="row items-center justify-between q-gutter-sm">
        <q-btn
          flat
          no-caps
          :label="t('installPage.back')"
          v-if="index"
          :disable="busy"
          :to="'/admin/setup?step=' + steps[index - 1]"
        />
        <q-space />
        <q-btn
          v-if="step !== 'finish'"
          unelevated
          no-caps
          color="primary"
          icon-right="mdi-chevron-right"
          :label="t('installPage.continue')"
          :disable="busy || (step === 'network' && invalidUrl)"
          :to="'/admin/setup?step=' + steps[index + 1]"
        />
        <q-btn
          v-else
          unelevated
          no-caps
          color="primary"
          icon="mdi-check"
          :label="scan ? t('setupGuide.startScan') : t('setupGuide.done')"
          :loading="busy"
          @click="finish"
        />
      </div>
    </div>
  </SetupFrame>
</template>
<script setup>
import SetupFrame from 'src/features/setup/SetupFrame.vue'
import { adminSteps as steps } from 'src/features/setup/setupSteps'
import {
  listLibraries,
  saveLibraryConfig,
  getTranscodingSettings,
  saveTranscodingSettings,
} from 'src/features/admin/libraries/libraryAdminService'
import { ref, computed, onMounted, watch } from 'vue'
import { onBeforeRouteUpdate, useRoute, useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { useQuasar } from 'quasar'
import { getInstallWizard, completeInstallWizard } from 'src/features/auth/authService'
import LinkSettings from 'src/features/admin/link/LinkSettings.vue'
import SetupAcquisition from 'src/features/setup/SetupAcquisition.vue'
import { useSettingsStore } from 'src/features/settings/settings'
import { useLibraryScan } from 'src/features/library/useLibraryScan'
import { isLibraryPath } from 'src/features/library/libraryPath'
import { publicOrigin } from 'src/shared/utils/serverAddress'

const { t } = useI18n()
const { startScan, scanFailed } = useLibraryScan()
const settings = useSettingsStore()
const route = useRoute(),
  router = useRouter(),
  q = useQuasar()
const index = computed(() => Math.max(0, steps.indexOf(route.query.step)))
const step = computed(() => steps[index.value])
const choices = ref([])
const wizard = ref(null),
  libraries = computed(() => choices.value.filter((row) => row.enabled)),
  error = ref(''),
  busy = ref(false)
const url = ref(''),
  savedUrl = ref(''),
  scan = ref(false)
const editorOpen = ref(false)
const draft = ref(null)
const savingLibrary = ref(false)
const libraryError = ref('')
function editLibrary(row) {
  draft.value = { row, enabled: row.enabled, path: row.path || '' }
  libraryError.value = ''
  editorOpen.value = true
}
function validLibraryPath(path) {
  if (!path) return !draft.value.enabled || t('adminLibrary.libraryPathRequired')
  return isLibraryPath(path) || t('setupGuide.invalidLibraryPath')
}
async function saveLibrary() {
  const { row, enabled, path } = draft.value
  if (savingLibrary.value || validLibraryPath(path) !== true) return
  savingLibrary.value = true
  libraryError.value = ''
  try {
    const saved = await saveLibraryConfig(row.type.toLowerCase(), {
      enable_library: enabled,
      ...(path && path !== row.path ? { library_path: path } : {}),
    })
    const previouslyEmpty = !libraries.value.length
    row.enabled = saved.enable_library
    row.path = saved.library_path
    if (!libraries.value.length) scan.value = false
    else if (previouslyEmpty) scan.value = true
    editorOpen.value = false
  } catch {
    libraryError.value = t('setupGuide.failed')
  } finally {
    savingLibrary.value = false
  }
}
const info = (key) => wizard.value?.steps.find((s) => s.id === key)
const checks = computed(() => info('system')?.details || {})
const providers = computed(() => info('metadata')?.details.configured_providers?.join(', '))
const validUrl = computed(() => publicOrigin(url.value))
const invalidUrl = computed(() => !!url.value && !validUrl.value)
const addressField = ref(null)
const saveFailed = ref(false)
const transcoding = ref(null)
const playbackFailed = ref(false)
const loadingPlayback = ref(false)

async function loadPlayback() {
  if (loadingPlayback.value) return
  loadingPlayback.value = true
  playbackFailed.value = false
  try {
    transcoding.value = (await getTranscodingSettings()).enabled
  } catch {
    playbackFailed.value = true
  } finally {
    loadingPlayback.value = false
  }
}
watch(
  () => wizard.value && step.value === 'playback',
  (active) => {
    if (active && transcoding.value === null) loadPlayback()
  },
)
async function toggleTranscoding(enabled) {
  if (busy.value || transcoding.value === null) return
  busy.value = true
  try {
    transcoding.value = (await saveTranscodingSettings({ enabled })).enabled
  } catch {
    // The change might have succeeded even if its response was lost.
    transcoding.value = null
    playbackFailed.value = true
  } finally {
    busy.value = false
  }
}
async function load() {
  error.value = ''
  try {
    const status = await getInstallWizard()
    if (status.completed) return router.replace('/admin/settings')
    choices.value = await listLibraries({ include_disabled: true })
    wizard.value = status
    savedUrl.value = url.value = info('network')?.details.app_url || ''
    scan.value = !!libraries.value.length
  } catch (reason) {
    if (reason.response?.status === 403) return router.replace('/admin/settings')
    error.value = t('setupGuide.failed')
  }
}
function resetAddress() {
  url.value = savedUrl.value
  saveFailed.value = false
}
async function saveAddress(notify = false) {
  if (busy.value) return false
  if (invalidUrl.value) {
    addressField.value?.focus()
    return false
  }
  if (validUrl.value === savedUrl.value) return true
  busy.value = true
  saveFailed.value = false
  try {
    await settings.updateSystemSettings({ app_url: validUrl.value })
    savedUrl.value = url.value = settings.publicUrl
  } catch {
    saveFailed.value = true
    addressField.value?.focus()
    return false
  } finally {
    busy.value = false
  }
  if (notify) q.notify({ type: 'positive', message: t('setupGuide.saved') })
  return true
}
// Step links, forward/back and browser history all use the same route.
onBeforeRouteUpdate(() => {
  if (busy.value || savingLibrary.value) return false
  if (step.value === 'network') return saveAddress()
})
async function finish() {
  if (busy.value || !wizard.value) return
  busy.value = true
  error.value = ''
  try {
    // Only the tab that actually closes onboarding may queue the initial scan.
    await completeInstallWizard()
  } catch (reason) {
    busy.value = false
    if (reason.response?.status === 403) return router.replace('/admin/settings')
    error.value = t('setupGuide.failed')
    return
  }
  wizard.value = null
  if (scan.value && libraries.value.length) {
    await startScan({ replace: true })
    if (scanFailed.value) {
      q.notify({ type: 'negative', message: t('setupGuide.scanFailed') })
      return router.replace('/admin/tasks')
    }
    return
  }
  return router.replace('/')
}
onMounted(load)
</script>
