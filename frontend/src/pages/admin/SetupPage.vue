<template>
  <q-page padding>
    <main class="setup q-py-lg">
      <div class="row items-center q-gutter-sm">
        <q-icon name="mdi-tune-variant" size="24px" color="primary" />
        <span class="text-overline">Streamarr</span><q-space />
        <q-btn flat no-caps icon="mdi-close" :label="t('setupGuide.later')" to="/" />
      </div>
      <h1 class="text-h4 q-my-md">{{ t('setupGuide.title') }}</h1>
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
        <q-linear-progress rounded size="5px" :value="(index + 1) / steps.length" class="q-mb-lg" />
        <div class="row q-col-gutter-lg">
          <nav class="col-12 col-sm-4">
            <q-list>
              <q-item
                v-for="(key, i) in steps"
                :key="key"
                clickable
                :active="index === i"
                active-class="bg-primary text-white"
                class="rounded-borders"
                :to="'/admin/setup?step=' + key"
                :aria-current="index === i ? 'step' : undefined"
              >
                <q-item-section avatar
                  ><q-icon :name="info(key)?.complete ? 'mdi-check-circle-outline' : icons[i]"
                /></q-item-section>
                <q-item-section>{{ t('setupGuide.' + key) }}</q-item-section>
              </q-item>
            </q-list>
          </nav>
          <section class="col-12 col-sm-8">
            <q-card flat bordered class="q-pa-lg">
              <h2 class="text-h5 q-mt-none">{{ t('setupGuide.' + step) }}</h2>
              <p class="text-grey-5">{{ t('setupGuide.' + step + 'Text') }}</p>
              <template v-if="step === 'libraries' || step === 'finish'">
                <q-list separator>
                  <q-item
                    v-for="row in step === 'libraries' ? choices : libraries"
                    :key="row.guid"
                    class="q-px-none"
                    :to="
                      step === 'libraries'
                        ? {
                            path: '/admin/libraries/' + row.type.toLowerCase(),
                            query: { setup: 'libraries' },
                          }
                        : undefined
                    "
                  >
                    <q-item-section avatar>
                      <q-icon
                        :name="row.enabled ? 'mdi-folder-check' : 'mdi-folder-outline'"
                        :color="row.enabled ? 'positive' : 'grey-6'"
                      />
                    </q-item-section>
                    <q-item-section>
                      <q-item-label>{{ t(row.type.toLowerCase()) }}</q-item-label>
                      <q-item-label caption style="overflow-wrap: anywhere">{{
                        row.path
                      }}</q-item-label>
                    </q-item-section>
                    <q-item-section v-if="step === 'libraries'" side>
                      <div class="row items-center">
                        {{ t(row.enabled ? 'adminLibrary.enabled' : 'adminLibrary.disabled') }}
                        <q-icon name="mdi-chevron-right" size="sm" />
                      </div>
                    </q-item-section>
                  </q-item>
                </q-list>
                <template v-if="step === 'libraries'">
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
                  <q-checkbox
                    v-if="libraries.length"
                    v-model="scan"
                    :label="t('setupGuide.scan')"
                  />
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
                <q-list>
                  <q-item
                    v-for="key in ['gpu', 'docker_socket', 'writable']"
                    :key="key"
                    class="q-px-none"
                  >
                    <q-item-section avatar
                      ><q-icon :name="checks[key] ? 'mdi-check-circle' : 'mdi-information-outline'"
                    /></q-item-section>
                    <q-item-section
                      >{{ t('setupGuide.' + key)
                      }}<q-item-label caption v-if="!checks[key]">{{
                        t('setupGuide.' + key + 'Hint')
                      }}</q-item-label></q-item-section
                    >
                  </q-item>
                </q-list>
                <p v-if="checks.free_bytes != null">
                  {{ (checks.free_bytes / 1073741824).toFixed(1) }} GiB {{ t('setupGuide.free') }}
                </p>
                <q-btn
                  outline
                  no-caps
                  icon="mdi-video"
                  :label="t('setupGuide.playback')"
                  to="/admin/transcoding?setup=playback"
                />
              </template>
              <template v-if="step === 'extensions'">
                <div class="q-gutter-sm">
                  <q-btn
                    outline
                    no-caps
                    icon="mdi-gamepad-variant"
                    label="Lightrays"
                    to="/admin/game-runtimes?setup=extensions"
                  />
                  <q-btn
                    outline
                    no-caps
                    icon="mdi-download"
                    label="Downloader"
                    to="/admin/downloaders?setup=extensions"
                  />
                </div>
                <pre>COMPOSE_PROFILES=gaming,search</pre>
              </template>
              <template v-if="step === 'network'">
                <q-input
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
            </q-card>
          </section>
        </div>
      </template>
    </main>
  </q-page>
</template>

<script setup>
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
import { runTask } from 'src/services/systemAdminService'

const { t } = useI18n()
const route = useRoute(),
  router = useRouter(),
  q = useQuasar()
const steps = ['libraries', 'metadata', 'playback', 'extensions', 'network', 'finish']
const icons = [
  'mdi-folder',
  'mdi-image-multiple',
  'mdi-video',
  'mdi-puzzle',
  'mdi-web',
  'mdi-flag-checkered',
]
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
async function load() {
  error.value = ''
  try {
    const [status, rows, settings] = await Promise.all([
      getInstallWizard(),
      listLibraries({ include_disabled: true }),
      getSystemSettings(),
    ])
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
.setup {
  max-width: 960px;
  margin: auto;
}
pre {
  overflow-x: auto;
  padding: 12px;
  background: rgba(127, 127, 127, 0.12);
  border-radius: 8px;
}
.q-item__section--avatar {
  min-width: 36px;
}
@media (max-width: 599px) {
  nav .q-list {
    display: flex;
    flex-wrap: wrap;
  }
  nav .q-item {
    min-height: 36px;
    font-size: 12px;
    padding: 4px 8px;
  }
  nav .q-item__section--avatar {
    display: none;
  }
}
</style>
