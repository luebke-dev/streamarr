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
          @click="$router.push('/auth/login')"
          class="q-mt-md"
          icon="mdi-login"
          unelevated
        />
      </q-card-section>
    </q-card>

    <q-form v-else-if="!unlocked" class="q-gutter-md" @submit="unlockSetup">
      <p>{{ t('installPage.setupKeyHint') }}</p>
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
      />
      <FormBanner v-if="error" :message="error" />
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
        <div class="q-gutter-md">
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

          <q-select
            v-model="form.locale"
            @update:model-value="changeLocale"
            :options="localeOptions"
            :label="$t('installPage.language')"
            outlined
            dark
            dense
            emit-value
            map-options
            :hint="$t('installPage.languageHint')"
            popup-content-class="bg-grey-10 text-white"
          >
            <template v-slot:prepend>
              <q-icon name="mdi-translate" />
            </template>
          </q-select>
        </div>

        <div class="row items-center q-gutter-sm q-mt-md">
          <q-btn
            unelevated
            @click="step = 2"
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
          <q-btn unelevated color="primary" :label="$t('installPage.continue')" @click="step = 3" />
          <q-btn
            flat
            icon="mdi-refresh"
            :label="t('setupGuide.recheck')"
            @click="checkInstallStatus"
          />
          <q-btn flat :label="$t('installPage.back')" @click="step = 1" />
        </div>
      </template>

      <!-- Step 3: Admin -->
      <template v-if="step === 3">
        <q-form class="q-gutter-md" @submit="step = 4">
          <q-input
            v-model.trim="form.first_name"
            :label="$t('installPage.firstName')"
            outlined
            dark
            dense
            :rules="[(val) => !!val || $t('installPage.firstNameRequired')]"
          >
            <template v-slot:prepend>
              <q-icon name="mdi-account" />
            </template>
          </q-input>

          <q-input
            v-model.trim="form.last_name"
            :label="$t('installPage.lastName')"
            outlined
            dark
            dense
            :rules="[(val) => !!val || $t('installPage.lastNameRequired')]"
          >
            <template v-slot:prepend>
              <q-icon name="mdi-account-outline" />
            </template>
          </q-input>

          <q-input
            v-model.trim="form.email"
            type="email"
            :label="$t('installPage.email')"
            outlined
            dark
            dense
            :rules="[
              (val) => !!val || $t('installPage.emailRequired'),
              (val) => isValidEmail(val) || $t('installPage.emailInvalid'),
            ]"
          >
            <template v-slot:prepend>
              <q-icon name="mdi-at" />
            </template>
          </q-input>

          <PasswordPairField
            v-model="form.password"
            v-model:confirm="form.password_confirm"
            :password-label="$t('installPage.password')"
            :confirm-label="$t('installPage.confirmPassword')"
            :dark="true"
            dense
            require-complexity
            :messages="{
              required: $t('installPage.passwordRequired'),
              minLength: $t('installPage.passwordMinLength'),
              complexity: $t('installPage.passwordComplexity'),
              confirmRequired: $t('installPage.confirmPasswordRequired'),
              mismatch: $t('installPage.passwordsMustMatch'),
            }"
          />
          <div class="row items-center q-gutter-sm q-mt-md">
            <q-btn
              unelevated
              type="submit"
              color="primary"
              :label="$t('installPage.continue')"
              icon-right="mdi-arrow-right"
            />
            <q-btn flat :label="$t('installPage.back')" @click="step = 2" />
          </div>
        </q-form>
      </template>

      <!-- Step 4: Confirm -->
      <template v-if="step === 4">
        <div class="q-gutter-md">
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
                <q-item-label>{{ $t('installPage.email') }}</q-item-label>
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
            @click="step = 3"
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
<script>
import SetupGraphics from 'src/features/setup/SetupGraphics.vue'
import { useGpuRefresh } from 'src/features/setup/gpuChoices'
import { defineComponent, ref, onMounted } from 'vue'
import { useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { getInstallStatus, getInstallWizard, setupInstall } from 'src/features/auth/authService'
import { useAuthStore } from 'src/shared/session/auth'
import { useSettingsStore } from 'src/features/settings/settings'
import { loadLocale } from 'src/i18n'
import { logger } from 'src/shared/utils/logger'
import SetupFrame from 'src/features/setup/SetupFrame.vue'
import { installSteps } from 'src/features/setup/setupSteps'
import PasswordPairField from 'src/shared/components/PasswordPairField.vue'
import FormBanner from 'src/shared/components/FormBanner.vue'

export default defineComponent({
  name: 'InstallPage',
  components: { SetupFrame, PasswordPairField, FormBanner, SetupGraphics },
  setup() {
    const router = useRouter()
    const { t, locale, availableLocales, setLocaleMessage } = useI18n({ useScope: 'global' })
    const auth = useAuthStore()
    const settings = useSettingsStore()
    const statusFailed = ref(false)

    const checkingStatus = ref(true)
    const alreadyInstalled = ref(false)
    const loading = ref(false)
    const error = ref('')
    const checks = ref({})
    const step = ref(1)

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

    const localeOptions = [
      { value: 'de-DE', label: 'Deutsch (Deutschland)' },
      { value: 'en-US', label: 'English (United States)' },
    ]

    const isValidEmail = (val) => {
      const emailPattern = /^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$/
      return emailPattern.test(val)
    }

    const getLocaleLabel = (locale) => {
      const option = localeOptions.find((o) => o.value === locale)
      return option ? option.label : locale
    }

    async function changeLocale(target) {
      if (!availableLocales.includes(target)) {
        const messages = await loadLocale(target)
        if (messages) setLocaleMessage(target, messages)
      }
      if (form.value.locale !== target) return
      locale.value = target
      settings.setLanguage(target)
    }

    const setupKey = ref('')
    const unlocked = ref(false)

    const lockSetup = () => {
      unlocked.value = false
      setupKey.value = ''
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
      loading.value = true
      error.value = ''
      try {
        checks.value = await readChecks(setupKey.value)
        unlocked.value = true
      } catch (err) {
        if (err.response?.status === 403) {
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
        else if (unlocked.value) await unlockSetup()
      } catch (err) {
        logger.error('Error checking install status:', err)
        statusFailed.value = true
      } finally {
        checkingStatus.value = false
      }
    }

    const handleInstall = async () => {
      try {
        loading.value = true
        error.value = ''

        const data = await setupInstall(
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

        if (!data.success) {
          error.value = t('installPage.error')
          return
        }
        setupKey.value = ''
        // The account already exists even if signing in fails. Never submit setup twice.
        const { email, password } = form.value
        form.value.password = form.value.password_confirm = ''
        try {
          await auth.localLogin(email, password)
        } catch {
          await router.replace({ path: '/auth/login', query: { redirect: '/admin/setup' } })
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
        error.value = err.response?.data?.detail || err.message || t('installPage.error')
      } finally {
        loading.value = false
      }
    }

    onMounted(() => {
      checkInstallStatus()
    })

    return {
      setupKey,
      unlocked,
      unlockSetup,
      checks,
      installSteps,
      checkingStatus,
      alreadyInstalled,
      loading,
      error,
      step,
      form,
      localeOptions,
      isValidEmail,
      getLocaleLabel,
      t,
      statusFailed,
      changeLocale,
      checkInstallStatus,
      handleInstall,
    }
  },
})
</script>

<style scoped>
.summary-list {
  background: #ffffff08;
  border: 1px solid #ffffff14;
}
:deep(.q-select .ellipsis) {
  white-space: normal;
  overflow-wrap: anywhere;
}
</style>
