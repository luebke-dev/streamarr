<template>
  <AuthFrame :title="$t(success ? 'resetPassword.done' : 'resetPassword.title')">
    <template v-if="!token">
      <p class="auth-description" role="alert">{{ $t('resetPassword.invalidLink') }}</p>
      <q-btn
        class="auth-primary q-mt-md"
        unelevated
        to="/auth/forgot-password"
        :label="$t('resetPassword.requestLink')"
      />
    </template>
    <p v-else-if="success" class="auth-description" role="status">
      {{ $t('resetPassword.successMessage') }}
    </p>
    <q-form v-else class="auth-form" @submit="handleSubmit">
      <AccountPasswordFields
        v-model="password"
        v-model:confirm="passwordConfirm"
        :label="$t('resetPassword.newPassword')"
      />
      <p v-if="error" class="auth-error" role="alert">{{ error }}</p>
      <q-btn
        type="submit"
        class="auth-primary"
        unelevated
        :loading="loading"
        :label="$t('resetPassword.submitButton')"
      />
    </q-form>
  </AuthFrame>
</template>

<script setup>
import { ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { useEmailLinkToken } from './useEmailLinkToken'
import { resetPassword } from './authService'
import AccountPasswordFields from './AccountPasswordFields.vue'
import AuthFrame from './AuthFrame.vue'

const { t } = useI18n()
const token = useEmailLinkToken()
const password = ref('')
const passwordConfirm = ref('')
const loading = ref(false)
const success = ref(false)
const error = ref('')

async function handleSubmit() {
  if (!token || loading.value || password.value !== passwordConfirm.value) return
  error.value = ''
  loading.value = true
  try {
    await resetPassword({ token, password: password.value })
    success.value = true
    password.value = ''
    passwordConfirm.value = ''
  } catch (err) {
    error.value = t(
      err.response?.status === 400 ? 'resetPassword.invalidLink' : 'resetPassword.failed',
    )
  } finally {
    loading.value = false
  }
}
</script>
