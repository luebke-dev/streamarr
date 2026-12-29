<template>
  <AuthFrame :title="heading">
    <div v-if="loading" role="status"><q-spinner size="26px" /></div>
    <template v-else-if="ready">
      <p class="auth-description">{{ t('auth.emailConfirmationHint') }}</p>
      <q-btn
        class="auth-primary q-mt-lg"
        unelevated
        :label="t('auth.confirmAddress')"
        @click="confirmAddress"
      />
    </template>
    <p v-else-if="success" class="auth-description" role="status">
      {{ t('auth.emailVerifiedDesc') }}
    </p>
    <p v-else class="auth-error" role="alert">{{ t('auth.verificationFailedHint') }}</p>
  </AuthFrame>
</template>

<script setup>
import { computed, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { useEmailLinkToken } from './useEmailLinkToken'
import { verifyEmail } from './authService'
import AuthFrame from './AuthFrame.vue'

const { t } = useI18n()
const token = useEmailLinkToken()
const loading = ref(false)
const ready = ref(!!token)
const success = ref(false)
const heading = computed(() => {
  if (loading.value) return t('auth.verifyingEmail')
  if (ready.value) return t('registerPage.checkEmailTitle')
  return t(success.value ? 'auth.emailVerified' : 'auth.verificationFailed')
})

async function confirmAddress() {
  if (!ready.value) return
  ready.value = false
  loading.value = true
  try {
    await verifyEmail(token)
    success.value = true
  } catch {
    success.value = false
  } finally {
    loading.value = false
  }
}
</script>
