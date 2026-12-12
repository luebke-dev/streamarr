<template>
  <q-page class="flex flex-center login-page" :style="backgroundStyle">
    <div v-if="backgroundTitle" class="bg-title-overlay">
      {{ backgroundTitle }}
    </div>

    <div class="install-wrapper q-pa-md">
      <div class="text-center q-mb-lg">
        <q-icon name="mdi-rocket-launch-outline" size="4rem" color="primary" />
        <h4 class="q-mt-md q-mb-none text-white">{{ $t('installPage.title') }}</h4>
        <p class="text-grey-5">{{ $t('installPage.subtitle') }}</p>
      </div>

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

      <!-- Install form -->
      <q-card v-else dark class="login-card q-pa-lg">
        <q-card-section>
          <FormBanner v-if="error" :message="error" />

          <q-stepper
            v-model="step"
            vertical
            flat
            color="primary"
            dark
            animated
            class="install-stepper"
          >
            <!-- Step 1: Site -->
            <q-step
              :name="1"
              :title="$t('installPage.step2Title')"
              :caption="$t('installPage.step2Caption')"
              icon="mdi-web"
              :done="step > 1"
            >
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

              <q-stepper-navigation>
                <q-btn
                  unelevated
                  @click="step = 2"
                  :disable="!form.site_name.trim()"
                  color="primary"
                  :label="$t('installPage.continue')"
                  icon-right="mdi-arrow-right"
                />
              </q-stepper-navigation>
            </q-step>

            <q-step :name="2" :title="$t('setupGuide.checks')" icon="mdi-server" :done="step > 2">
              <q-list dark>
                <q-item
                  v-for="key in ['database', 'writable', 'space_available', 'gpu']"
                  :key="key"
                >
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
              <q-stepper-navigation>
                <q-btn
                  unelevated
                  color="primary"
                  :label="$t('installPage.continue')"
                  @click="step = 3"
                />
                <q-btn
                  flat
                  icon="mdi-refresh"
                  :label="t('setupGuide.recheck')"
                  @click="checkInstallStatus"
                />
                <q-btn flat :label="$t('installPage.back')" @click="step = 1" />
              </q-stepper-navigation>
            </q-step>

            <!-- Step 3: Admin -->
            <q-step
              :name="3"
              :title="$t('installPage.step1Title')"
              :caption="$t('installPage.step1Caption')"
              icon="mdi-account-star"
              :done="step > 3"
            >
              <q-form class="q-gutter-md" @submit="step = 4">
                <div class="row q-col-gutter-md">
                  <q-input
                    v-model.trim="form.first_name"
                    :label="$t('installPage.firstName')"
                    outlined
                    dark
                    dense
                    :rules="[(val) => !!val || $t('installPage.firstNameRequired')]"
                    class="col-12 col-sm"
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
                    class="col-12 col-sm"
                  >
                    <template v-slot:prepend>
                      <q-icon name="mdi-account-outline" />
                    </template>
                  </q-input>
                </div>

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
                <q-stepper-navigation>
                  <q-btn
                    unelevated
                    type="submit"
                    color="primary"
                    :label="$t('installPage.continue')"
                    icon-right="mdi-arrow-right"
                  />
                  <q-btn flat :label="$t('installPage.back')" @click="step = 2" />
                </q-stepper-navigation>
              </q-form>
            </q-step>

            <!-- Step 4: Confirm -->
            <q-step
              :name="4"
              :title="$t('installPage.step3Title')"
              :caption="$t('installPage.step3Caption')"
              icon="mdi-check-all"
            >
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

              <FormBanner v-if="error" :message="error" class="q-mt-md" no-margin />

              <q-stepper-navigation>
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
              </q-stepper-navigation>
            </q-step>
          </q-stepper>
        </q-card-section>
      </q-card>
    </div>
  </q-page>
</template>

<script>
import { defineComponent, ref, onMounted } from 'vue'
import { useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { getInstallStatus, getInstallWizard, setupInstall } from 'src/services/authService'
import { useAuthStore } from 'src/stores/auth'
import { useSettingsStore } from 'src/stores/settings'
import { loadLocale } from 'src/i18n'
import { logger } from 'src/utils/logger'
import { useBackgroundRotation } from 'src/composables/useBackgroundRotation'
import PasswordPairField from 'src/components/PasswordPairField.vue'
import FormBanner from 'src/components/FormBanner.vue'

export default defineComponent({
  name: 'InstallPage',
  components: { PasswordPairField, FormBanner },
  setup() {
    const router = useRouter()
    const { t, locale, availableLocales, setLocaleMessage } = useI18n({ useScope: 'global' })
    const auth = useAuthStore()
    const settings = useSettingsStore()
    const statusFailed = ref(false)
    const { backgroundStyle, backgroundTitle } = useBackgroundRotation()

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

    const checkInstallStatus = async () => {
      try {
        checkingStatus.value = true
        statusFailed.value = false
        const data = await getInstallStatus()
        alreadyInstalled.value = data.installed
        if (!data.installed) {
          const wizard = await getInstallWizard()
          checks.value = wizard.steps.find((item) => item.id === 'system')?.details || {}
        }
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

        const data = await setupInstall({
          email: form.value.email,
          password: form.value.password,
          first_name: form.value.first_name,
          last_name: form.value.last_name,
          site_name: form.value.site_name,
          locale: form.value.locale,
        })

        if (!data.success) {
          error.value = t('installPage.error')
          return
        }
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
      checks,
      backgroundStyle,
      backgroundTitle,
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

<style lang="scss" scoped>
@import 'src/css/auth-layout';

.install-wrapper {
  width: 100%;
  max-width: 720px;
}

.login-card {
  border-radius: 12px;
  overflow: hidden;
}

.summary-list {
  background: rgba(255, 255, 255, 0.03);
  border: 1px solid rgba(255, 255, 255, 0.08);
}

/* Stepper sits inside the auth card already; strip its own background
   so it doesn't read as a nested card. */
.install-stepper {
  background: transparent !important;
}

:deep(.install-stepper .q-stepper__step-inner) {
  padding-left: 32px;
}
</style>
