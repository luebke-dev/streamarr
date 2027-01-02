<template>
  <SetupFrame :step="installSteps[step - 1]">
    <!-- Loading -->
    <div v-if="checkingStatus" class="text-center q-py-xl">
      <q-spinner-dots size="3rem" color="primary" />
      <p class="q-mt-md text-grey-4">{{ $t('installPage.checkingStatus') }}</p>
    </div>

    <q-card v-else-if="statusFailed" dark class="login-card q-pa-lg" role="alert">
      <FormBanner :message="t('setupGuide.statusFailed')" />
      <q-btn
        color="primary"
        icon="mdi-refresh"
        :label="t('setupGuide.retry')"
        @click="checkInstallStatus"
      />
    </q-card>

    <!-- Already installed -->
    <q-card v-else-if="alreadyInstalled" dark class="login-card q-pa-lg">
      <q-card-section class="text-center">
        <q-icon name="mdi-check-circle" size="3rem" color="positive" />
        <h5 class="q-mt-md q-mb-sm text-positive">{{ $t('installPage.alreadyInstalled') }}</h5>
        <p class="text-grey-4">{{ $t('installPage.alreadyInstalledHint') }}</p>
        <q-btn
          color="primary"
          :label="$t('installPage.goToLogin')"
          :to="loginRoute"
          class="q-mt-md"
          icon="mdi-login"
          unelevated
        />
      </q-card-section>
    </q-card>

    <q-form v-else-if="!unlocked" class="install-fields" @submit="unlockSetup">
      <p class="q-ma-none">{{ t('installPage.setupKeyHint') }}</p>
      <code class="block text-wrap" style="overflow-wrap: anywhere">
        docker compose run --rm --no-deps backend python -m streamarr.runtime.setup_key
      </code>
      <q-input
        v-model.trim="setupKey"
        type="password"
        autocomplete="off"
        :label="t('installPage.setupKey')"
        outlined
        dark
        maxlength="128"
        :readonly="loading"
      />
      <FormBanner v-if="error" :message="error" no-margin />
      <q-btn
        type="submit"
        color="primary"
        :disable="!setupKey"
        :loading="loading"
        :label="t('installPage.continue')"
      />
    </q-form>

    <template v-else>
      <FormBanner v-if="error" :message="error" />
      <!-- Step 1: Site -->
      <template v-if="step === 1">
        <div class="install-fields">
          <q-input
            v-model.trim="form.site_name"
            maxlength="100"
            :label="$t('installPage.siteName')"
            outlined
            dark
            dense
            :hint="$t('installPage.siteNameHint')"
          >
            <template v-slot:prepend>
              <q-icon name="mdi-web" />
            </template>
          </q-input>

          <LanguageSelect
            v-model="form.locale"
            :options="UI_LANGUAGES"
            :label="$t('installPage.language')"
            :hint="$t('installPage.languageHint')"
            prepend-icon="mdi-translate"
            dark
            popup-content-class="bg-grey-10 text-white"
            @update:model-value="changeLocale"
          />
        </div>

        <div class="row items-center q-gutter-sm q-mt-md">
          <q-btn
            unelevated
            @click="goToStep(2)"
            :disable="!form.site_name.trim()"
            color="primary"
            :label="$t('installPage.continue')"
            icon-right="mdi-arrow-right"
          />
        </div>
      </template>

      <template v-if="step === 2">
        <q-list dark>
          <q-item v-for="key in ['database', 'writable', 'space_available']" :key="key">
            <q-item-section avatar>
              <q-icon
                :name="checks[key] ? 'mdi-check-circle' : 'mdi-information-outline'"
                :color="checks[key] ? 'positive' : 'warning'"
              />
            </q-item-section>
            <q-item-section
              >{{ $t('setupGuide.' + key) }}
              <q-item-label caption v-if="!checks[key]">{{
                $t('setupGuide.' + key + 'Hint')
              }}</q-item-label>
            </q-item-section>
          </q-item>
        </q-list>
        <SetupGraphics v-model="form.graphics" :checks="checks" />
        <div class="row items-center q-gutter-sm q-mt-md">
          <q-btn
            unelevated
            color="primary"
            :label="$t('installPage.continue')"
            @click="goToStep(3)"
          />
          <q-btn
            flat
            icon="mdi-refresh"
            :label="t('setupGuide.recheck')"
            @click="checkInstallStatus"
          />
          <q-btn flat :label="$t('installPage.back')" @click="goToStep(1)" />
        </div>
      </template>

      <!-- Step 3: Admin -->
      <template v-if="step === 3">
        <q-form class="install-fields" @submit="goToStep(4)">
          <AccountIdentityFields
            v-model:first-name="form.first_name"
            v-model:last-name="form.last_name"
            v-model:email="form.email"
            dense
            icons
          />
          <AccountPasswordFields
            v-model="form.password"
            v-model:confirm="form.password_confirm"
            dense
          />
          <div class="row items-center q-gutter-sm">
            <q-btn
              unelevated
              type="submit"
              color="primary"
              :label="$t('installPage.continue')"
              icon-right="mdi-arrow-right"
            />
            <q-btn flat :label="$t('installPage.back')" @click="goToStep(2)" />
          </div>
        </q-form>
      </template>

      <!-- Step 4: Confirm -->
      <template v-if="step === 4">
        <div class="install-fields">
          <FormBanner
            type="info"
            icon="mdi-information"
            :message="$t('installPage.confirmationInfo')"
            no-margin
          />

          <q-list dark separator class="summary-list rounded-borders">
            <q-item>
              <q-item-section avatar>
                <q-icon name="mdi-account" color="primary" />
              </q-item-section>
              <q-item-section>
                <q-item-label>{{ $t('installPage.adminAccount') }}</q-item-label>
                <q-item-label caption class="text-grey-5">
                  {{ form.first_name }} {{ form.last_name }}
                </q-item-label>
              </q-item-section>
            </q-item>

            <q-item>
              <q-item-section avatar>
                <q-icon name="mdi-email" color="primary" />
              </q-item-section>
              <q-item-section>
                <q-item-label>{{ $t('registerPage.email') }}</q-item-label>
                <q-item-label caption class="text-grey-5">{{ form.email }}</q-item-label>
              </q-item-section>
            </q-item>

            <q-item>
              <q-item-section avatar>
                <q-icon name="mdi-web" color="primary" />
              </q-item-section>
              <q-item-section>
                <q-item-label>{{ $t('installPage.siteName') }}</q-item-label>
                <q-item-label caption class="text-grey-5">{{ form.site_name }}</q-item-label>
              </q-item-section>
            </q-item>

            <q-item>
              <q-item-section avatar>
                <q-icon name="mdi-translate" color="primary" />
              </q-item-section>
              <q-item-section>
                <q-item-label>{{ $t('installPage.language') }}</q-item-label>
                <q-item-label caption class="text-grey-5">
                  {{ getLocaleLabel(form.locale) }}
                </q-item-label>
              </q-item-section>
            </q-item>
          </q-list>
        </div>

        <div class="row items-center q-gutter-sm q-mt-md">
          <q-btn
            unelevated
            @click="handleInstall"
            color="primary"
            :label="$t('installPage.completeSetup')"
            icon="mdi-check"
            :loading="loading"
          />
          <q-btn
            flat
            @click="goToStep(3)"
            color="primary"
            :label="$t('installPage.back')"
            icon="mdi-arrow-left"
            class="q-ml-sm"
            :disable="loading"
          />
        </div>
      </template>
    </template>
  </SetupFrame>
</template>
<script setup>
import LanguageSelect from 'src/shared/components/LanguageSelect.vue'
import SetupGraphics from 'src/features/setup/SetupGraphics.vue'
import { useGpuRefresh } from 'src/features/setup/gpuChoices'
import { ref } from 'vue'
import { useRouter, useRoute } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { getInstallStatus, getInstallWizard, setupInstall } from 'src/features/auth/authService'
import { useAuthStore } from 'src/shared/session/auth'
import { useSettingsStore } from 'src/features/settings/settings'
import { ensureLocale } from 'src/i18n'
import { UI_LANGUAGES } from 'src/shared/utils/mediaLanguages'
import { logger } from 'src/shared/utils/logger'
import SetupFrame from 'src/features/setup/SetupFrame.vue'
import { installSteps } from 'src/features/setup/setupSteps'
import AccountIdentityFields from 'src/features/auth/AccountIdentityFields.vue'
import AccountPasswordFields from 'src/features/auth/AccountPasswordFields.vue'
import FormBanner from 'src/shared/components/FormBanner.vue'

const router = useRouter()
const loginRoute = { path: '/auth/login', query: { redirect: '/admin/setup' } }
const i18n = useI18n({ useScope: 'global' })
const { t, locale } = i18n
const auth = useAuthStore()
const settings = useSettingsStore()
const statusFailed = ref(useRoute().meta?.installStatusFailed === true)

const checkingStatus = ref(false)
const alreadyInstalled = ref(false)
const loading = ref(false)
const error = ref('')
const checks = ref({})
const step = ref(1)

function goToStep(next) {
  error.value = ''
  step.value = next
}

const form = ref({
  first_name: '',
  last_name: '',
  email: '',
  password: '',
  password_confirm: '',
  graphics: {},
  site_name: 'Streamarr',
  locale: locale.value,
})

const getLocaleLabel = (locale) => {
  const option = UI_LANGUAGES.find((o) => o.value === locale)
  return option ? option.label : locale
}

async function changeLocale(target) {
  const loaded = await ensureLocale(i18n, target)
  if (form.value.locale !== target) return
  if (!loaded) {
    form.value.locale = locale.value
    error.value = t('setupGuide.languageFailed')
    return
  }
  error.value = ''
  locale.value = target
  settings.setLanguage(target)
}

const setupKey = ref('')
const unlocked = ref(false)

const lockSetup = () => {
  unlocked.value = false
  setupKey.value = ''
  step.value = 1
  form.value.password = form.value.password_confirm = ''
  form.value.graphics = {}
  checks.value = {}
}

const readChecks = async (key) => {
  const wizard = await getInstallWizard(key)
  return wizard.steps.find((item) => item.id === 'system')?.details || {}
}
useGpuRefresh(
  () => (step.value === 2 ? checks.value.graphics?.devices : undefined),
  async () => {
    const key = setupKey.value
    if (!unlocked.value || loading.value || !key) return
    const result = await readChecks(key)
    if (key === setupKey.value && unlocked.value && step.value === 2 && !loading.value) {
      checks.value = result
    }
  },
)

const unlockSetup = async () => {
  if (loading.value || !setupKey.value) return
  loading.value = true
  error.value = ''
  try {
    checks.value = await readChecks(setupKey.value)
    unlocked.value = true
  } catch (err) {
    if (err.response?.status === 401) {
      lockSetup()
      alreadyInstalled.value = true
    } else if (err.response?.status === 403) {
      lockSetup()
      error.value = t('installPage.invalidKey')
    } else {
      error.value = t('setupGuide.statusFailed')
    }
  } finally {
    loading.value = false
  }
}

const checkInstallStatus = async () => {
  try {
    checkingStatus.value = true
    statusFailed.value = false
    const data = await getInstallStatus()
    alreadyInstalled.value = data.installed
    if (data.installed) lockSetup()
    else if (unlocked.value && step.value === 2) await unlockSetup()
  } catch (err) {
    logger.error('Error checking install status:', err.response?.status)
    statusFailed.value = true
  } finally {
    checkingStatus.value = false
  }
}

const handleInstall = async () => {
  if (
    !unlocked.value ||
    !setupKey.value ||
    loading.value ||
    checkingStatus.value ||
    statusFailed.value
  )
    return
  try {
    loading.value = true
    error.value = ''

    await setupInstall(
      {
        email: form.value.email,
        password: form.value.password,
        first_name: form.value.first_name,
        last_name: form.value.last_name,
        site_name: form.value.site_name,
        locale: form.value.locale,
        graphics: form.value.graphics,
      },
      setupKey.value,
    )

    setupKey.value = ''
    // The account already exists even if signing in fails. Never submit setup twice.
    const { email, password } = form.value
    form.value.password = form.value.password_confirm = ''
    try {
      await auth.localLogin(email, password)
    } catch {
      await router.replace(loginRoute)
      return
    }
    await router.replace('/admin/setup')
  } catch (err) {
    if (err.response?.status === 403) {
      lockSetup()
      error.value = t('installPage.invalidKey')
      await checkInstallStatus()
      return
    }
    logger.error('Installation error:', err.response?.status)
    if (err.response?.status === 422) {
      const graphics = err.response.data?.detail?.code === 'invalid_graphics'
      step.value = graphics ? 2 : 3
      error.value = t(graphics ? 'installPage.reviewGraphics' : 'installPage.reviewAccount')
    } else {
      error.value = t('installPage.error')
      // The server may have committed the account before the connection failed.
      if (!err.response || err.response.status >= 500) await checkInstallStatus()
    }
  } finally {
    loading.value = false
  }
}
</script>

<style scoped>
.install-fields {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 16px;
}
.install-fields > .q-btn {
  justify-self: start;
}
.summary-list {
  background: #ffffff08;
  border: 1px solid #ffffff14;
}
:deep(.q-select .ellipsis) {
  white-space: normal;
  overflow-wrap: anywhere;
}
</style>
