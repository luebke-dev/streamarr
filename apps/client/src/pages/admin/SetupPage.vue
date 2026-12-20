<template>
  <SetupFrame admin :step="scanRun ? 'finish' : step">
    <q-banner v-if="error" class="bg-negative text-white rounded-borders"
      >{{ error }}
      <q-btn
        flat
        icon="mdi-refresh"
        :aria-label="t('setupGuide.retry')"
        @click="pendingRun ? finish() : load()"
      />
    </q-banner>
    <q-spinner v-if="!scanRun && !wizard && !error" size="32px" />
    <SetupScan v-if="scanRun" :key="scanRun" :run-id="scanRun" />
    <template v-else-if="wizard">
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
            <q-card v-if="draft" dark class="library-editor q-pa-lg">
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
          <q-toggle
            dark
            v-if="transcoding !== null"
            :model-value="transcoding"
            :disable="busy || (!transcoding && !checks.graphics?.docker_ready)"
            :label="t('transcodingPage.enableTranscoding')"
            @update:model-value="toggleTranscoding"
          />
          <p v-if="!checks.graphics?.docker_ready" class="text-grey-5">
            {{ t('setupGuide.docker_socketHint') }}
          </p>
        </div>
        <q-btn
          outline
          no-caps
          icon="mdi-video"
          :label="t('setupGuide.playback')"
          to="/admin/transcoding?setup=playback"
        />
      </template>
      <template v-if="step === 'extensions'">
        <SetupAcquisition />
        <div class="q-gutter-sm">
          <q-btn
            outline
            no-caps
            icon="mdi-gamepad-variant"
            label="Lightrays"
            to="/admin/game-runtimes?setup=extensions"
          />
        </div>
      </template>
      <template v-if="step === 'network'">
        <q-input
          dark
          outlined
          v-model.trim="url"
          label="URL"
          placeholder="https://streamarr.example.org"
          :error="!!url && !validUrl"
          :error-message="t('setupGuide.invalidUrl')"
        />
        <q-btn
          outline
          no-caps
          icon="mdi-content-save"
          :disable="!validUrl || url === savedUrl"
          :loading="busy"
          :label="t('common.save')"
          @click="save"
        />
      </template>
      <q-separator class="q-my-lg" />
      <div class="row items-center justify-between q-gutter-sm">
        <q-btn
          flat
          no-caps
          :label="t('installPage.back')"
          v-if="index"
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
    </template>
  </SetupFrame>
</template>
<script setup>
import SetupFrame from 'src/components/SetupFrame.vue'
import { adminSteps as steps } from 'src/components/setupSteps'
import {
  saveLibraryConfig,
  getTranscodingSettings,
  saveTranscodingSettings,
} from 'src/services/libraryAdminService'
import { ref, computed, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { useQuasar } from 'quasar'
import { getInstallWizard, completeInstallWizard } from 'src/services/authService'
import {
  listLibraries,
  getSystemSettings,
  savePublicUrl,
} from 'src/services/acquisitionAdminService'
import SetupScan from './SetupScan.vue'
import SetupAcquisition from 'src/components/admin/SetupAcquisition.vue'
import { runTask } from 'src/services/systemAdminService'

const { t } = useI18n()
const route = useRoute(),
  router = useRouter(),
  q = useQuasar()
const index = computed(() => Math.max(0, steps.indexOf(route.query.step)))
const step = computed(() => steps[index.value])
const scanRun = computed(() =>
  typeof route.query.run === 'string' && /^[a-zA-Z0-9_-]+$/.test(route.query.run)
    ? route.query.run
    : '',
)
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
  const parts = path.split('/')
  return (
    (path.startsWith('/') &&
      !parts.includes('..') &&
      parts.some((part) => part && part !== '.') &&
      !path.includes('\0')) ||
    t('setupGuide.invalidLibraryPath')
  )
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
    else if (previouslyEmpty && !wizard.value.completed) scan.value = true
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
const validUrl = computed(() => {
  try {
    const parsed = new URL(url.value)
    return (
      ['http:', 'https:'].includes(parsed.protocol) &&
      !parsed.username &&
      !parsed.password &&
      parsed.pathname === '/' &&
      !parsed.search &&
      !parsed.hash
    )
  } catch {
    return false
  }
})
const transcoding = ref(null)
async function toggleTranscoding(enabled) {
  busy.value = true
  error.value = ''
  try {
    transcoding.value = (await saveTranscodingSettings({ enabled })).enabled
  } catch {
    error.value = t('setupGuide.failed')
  } finally {
    busy.value = false
  }
}
async function load() {
  error.value = ''
  try {
    const [status, rows, settings, playback] = await Promise.all([
      getInstallWizard(),
      listLibraries({ include_disabled: true }),
      getSystemSettings(),
      getTranscodingSettings().catch(() => null),
    ])
    transcoding.value = playback?.enabled ?? null
    choices.value = rows
    savedUrl.value = settings.app_url || ''
    url.value =
      savedUrl.value || (['http:', 'https:'].includes(location.protocol) ? location.origin : '')
    scan.value = !status.completed && !!libraries.value.length
    wizard.value = status
  } catch {
    error.value = t('setupGuide.failed')
  }
}
async function save() {
  if (!validUrl.value) return
  busy.value = true
  error.value = ''
  try {
    const result = await savePublicUrl(new URL(url.value).origin)
    savedUrl.value = url.value = result.app_url
    q.notify({ type: 'positive', message: t('setupGuide.saved') })
  } catch {
    error.value = t('setupGuide.failed')
  } finally {
    busy.value = false
  }
}
const pendingRun = ref('')
async function finish() {
  if (busy.value) return
  busy.value = true
  error.value = ''
  try {
    if (scan.value && libraries.value.length && !pendingRun.value) {
      const job = await runTask('scan_media_libraries')
      pendingRun.value = job.run_id
    }
    await completeInstallWizard()
    await router.replace(
      pendingRun.value
        ? { path: '/admin/setup', query: { step: 'finish', run: pendingRun.value } }
        : '/',
    )
  } catch {
    error.value = t('setupGuide.failed')
  } finally {
    busy.value = false
  }
}
watch(
  scanRun,
  (run) => {
    if (!run) {
      pendingRun.value = ''
      load()
    }
  },
  { immediate: true },
)
</script>

<style scoped>
.library-editor {
  width: 460px;
  max-width: 94vw;
  border-radius: 16px;
}

.q-item__section--avatar {
  min-width: 36px;
}
</style>
