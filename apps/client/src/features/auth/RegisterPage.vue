<template>
  <AuthFrame :title="heading">
    <div v-if="validating" role="status" class="row items-center q-gutter-sm">
      <q-spinner size="22px" /><span>{{ t('registerPage.validatingInvite') }}</span>
    </div>
    <p v-else-if="problem" role="alert" class="auth-description">{{ problem }}</p>
    <template v-else-if="registeredEmail">
      <p role="status" class="auth-description">
        {{ t('registerPage.checkEmailBody', { email: registeredEmail }) }}
      </p>
      <q-btn
        flat
        class="auth-alternative q-mt-lg"
        :loading="resendLoading"
        :label="t('registerPage.resendVerification')"
        @click="handleResend"
      />
    </template>

    <q-form v-else-if="canRegister" class="auth-form" @submit="handleRegister">
      <div v-if="inviteInfo" class="invitation">
        <q-icon name="mdi-email-check-outline" size="24px" />
        <div>
          <strong>{{
            inviter
              ? t('registerPage.invitedBy', { name: inviter })
              : t('registerPage.systemInvite')
          }}</strong>
          <div v-if="inviteInfo.expires_at" class="text-caption">
            {{
              t('registerPage.expiresAt', {
                date: new Date(inviteInfo.expires_at).toLocaleString(locale),
              })
            }}
          </div>
        </div>
      </div>
      <q-input
        v-model.trim="form.first_name"
        autocomplete="given-name"
        :label="t('registerPage.firstName')"
        outlined
        dark
        lazy-rules
        hide-bottom-space
        :rules="[(val) => !!val?.trim() || t('registerPage.firstNameRequired')]"
      />
      <q-input
        v-model.trim="form.last_name"
        autocomplete="family-name"
        :label="t('registerPage.lastName')"
        outlined
        dark
        lazy-rules
        hide-bottom-space
        :rules="[(val) => !!val?.trim() || t('registerPage.lastNameRequired')]"
      />
      <q-input
        v-model.trim="form.email"
        type="email"
        autocomplete="email"
        autocapitalize="off"
        spellcheck="false"
        :label="t('registerPage.email')"
        outlined
        dark
        lazy-rules
        hide-bottom-space
        :rules="[
          (val) => !!val || t('registerPage.emailRequired'),
          (val) => /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(val) || t('registerPage.emailInvalid'),
        ]"
      />
      <q-input
        v-model.trim="form.preferred_username"
        autocomplete="username"
        autocapitalize="off"
        spellcheck="false"
        :label="t('registerPage.username')"
        outlined
        dark
        hide-bottom-space
      />
      <AccountPasswordFields
        v-if="auth.localAuthEnabled"
        v-model="form.password"
        v-model:confirm="confirm"
      />
      <q-expansion-item
        icon="mdi-translate"
        :label="t('registerPage.languageSettings')"
        class="languages"
      >
        <div class="auth-form q-pt-sm">
          <q-select
            v-model="form.ui_language"
            :options="UI_LANGUAGES"
            :label="t('registerPage.uiLanguage')"
            :option-label="languageLabel"
            outlined
            dark
            emit-value
            map-options
          />
          <q-select
            v-model="form.audio_languages"
            :options="MEDIA_LANGUAGES"
            :label="t('registerPage.audioLanguages')"
            :option-label="languageLabel"
            outlined
            dark
            emit-value
            map-options
            multiple
            use-chips
          />
          <div v-if="form.audio_languages.length > 1">
            <p class="text-caption text-grey-5 q-mb-xs">
              {{ t('registerPage.audioLanguagesHint') }}
            </p>
            <div
              v-for="(lang, index) in form.audio_languages"
              :key="lang"
              class="row items-center no-wrap"
            >
              <span class="col">{{ index + 1 }}. {{ getMediaLanguageLabel(lang) }}</span>
              <q-btn
                v-for="direction in [-1, 1]"
                :key="direction"
                flat
                round
                type="button"
                :icon="direction < 0 ? 'mdi-arrow-up' : 'mdi-arrow-down'"
                :aria-label="
                  t(direction < 0 ? 'registerPage.moveUp' : 'registerPage.moveDown', {
                    name: getMediaLanguageLabel(lang),
                  })
                "
                :disable="!form.audio_languages[index + direction]"
                @click="moveAudioLanguage(index, direction)"
              />
            </div>
          </div>
          <q-select
            v-model="form.subtitle_language"
            :options="SUBTITLE_LANGUAGES"
            :label="t('registerPage.subtitleLanguage')"
            :option-label="languageLabel"
            outlined
            dark
            emit-value
            map-options
            clearable
            :hint="t('registerPage.subtitleHint')"
          />
        </div>
      </q-expansion-item>
      <p v-if="error" role="alert" class="auth-error">{{ error }}</p>
      <q-btn
        type="submit"
        class="auth-primary"
        unelevated
        :loading="loading"
        :label="t('registerPage.createAccount')"
      />
    </q-form>
  </AuthFrame>
</template>

<script setup>
import { computed, reactive, ref, watch } from 'vue'
import { useQuasar } from 'quasar'
import { useRoute } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { useAuthStore } from 'src/shared/session/auth'
import {
  MEDIA_LANGUAGES,
  SUBTITLE_LANGUAGES,
  UI_LANGUAGES,
  getMediaLanguageLabel,
} from 'src/shared/utils/mediaLanguages'
import { registerAccount, resendVerification, validateInvite } from './authService'
import AccountPasswordFields from './AccountPasswordFields.vue'
import AuthFrame from './AuthFrame.vue'

const route = useRoute()
const auth = useAuthStore()
const { t, locale } = useI18n()
const $q = useQuasar()
const form = reactive({
  first_name: '',
  last_name: '',
  email: '',
  preferred_username: '',
  password: '',
  ui_language: locale.value,
  audio_languages: [locale.value.split('-')[0]],
  subtitle_language: null,
})
const confirm = ref('')
const loading = ref(false)
const resendLoading = ref(false)
const registeredEmail = ref('')
const error = ref('')
const validating = ref(false)
const inviteInfo = ref(null)
const problem = ref('')
const invite = computed(() => route.params.token ?? route.query.invite)
const inviter = computed(() => {
  const person = inviteInfo.value?.created_by
  return [person?.first_name, person?.last_name].filter(Boolean).join(' ')
})
const canRegister = computed(() =>
  invite.value === undefined ? auth.openRegistration : inviteInfo.value?.valid === true,
)
const heading = computed(() => {
  if (registeredEmail.value) return t('registerPage.checkEmailTitle')
  if (problem.value && invite.value !== undefined) return t('registerPage.invalidInvite')
  return t('registerPage.title')
})

// A broken or disabled invitation must never silently become public registration.
watch(
  invite,
  async (token, _, onCleanup) => {
    inviteInfo.value = null
    registeredEmail.value = ''
    error.value = ''
    form.password = confirm.value = ''
    validating.value = false
    problem.value = ''
    if (token === undefined) {
      if (!auth.openRegistration) problem.value = t('registerPage.registrationClosed')
      return
    }
    if (typeof token !== 'string' || !token.trim()) {
      problem.value = t('registerPage.inviteValidationFailed')
      return
    }
    let current = true
    onCleanup(() => {
      current = false
    })
    validating.value = true
    try {
      const data = await validateInvite(token)
      if (!current) return
      if (data?.valid === true) inviteInfo.value = data
      else problem.value = t('registerPage.inviteValidationFailed')
    } catch (err) {
      if (current)
        problem.value = t(
          err.response?.status === 403
            ? 'registerPage.invitesDisabled'
            : 'registerPage.inviteValidationFailed',
        )
    } finally {
      if (current) validating.value = false
    }
  },
  { immediate: true },
)

function languageLabel(language) {
  return language ? [language.flag, language.label].filter(Boolean).join(' ') : ''
}

function moveAudioLanguage(index, direction) {
  const languages = form.audio_languages
  const to = index + direction
  if (languages[to]) languages.splice(to, 0, ...languages.splice(index, 1))
}

async function handleRegister() {
  if (
    !canRegister.value ||
    validating.value ||
    loading.value ||
    problem.value ||
    registeredEmail.value
  )
    return
  const token = invite.value
  const email = form.email
  loading.value = true
  error.value = ''
  try {
    const result = await registerAccount(
      {
        ...form,
        preferred_username: form.preferred_username || null,
        password: auth.localAuthEnabled ? form.password : null,
      },
      token,
    )
    if (invite.value !== token) return
    registeredEmail.value = result?.email || email
    form.password = confirm.value = ''
  } catch (err) {
    if (invite.value !== token) return
    if (err.response?.status === 403) {
      problem.value = t(
        invite.value === undefined
          ? 'registerPage.registrationClosed'
          : 'registerPage.invitesDisabled',
      )
    } else {
      const detail = err.response?.data?.detail
      error.value = typeof detail === 'string' ? detail : t('registerPage.registrationFailed')
    }
  } finally {
    loading.value = false
  }
}

async function handleResend() {
  if (!registeredEmail.value || resendLoading.value) return
  resendLoading.value = true
  try {
    await resendVerification(registeredEmail.value)
    $q.notify({ type: 'positive', message: t('registerPage.verificationResent') })
  } catch {
    $q.notify({ type: 'negative', message: t('registerPage.registrationFailed') })
  } finally {
    resendLoading.value = false
  }
}
</script>

<style scoped>
.invitation {
  color: #ddecff;
  display: flex;
  gap: 12px;
  align-items: center;
  padding: 12px 14px;
  background: #1976d220;
  border-radius: 12px;
}
.languages :deep(.q-item) {
  padding: 0;
  color: var(--auth-muted);
}
.languages :deep(.q-item__section--avatar) {
  min-width: 38px;
}
</style>
