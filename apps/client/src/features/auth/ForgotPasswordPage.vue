<template>
  <AuthFrame
    :title="$t(submitted ? 'forgotPassword.checkInbox' : 'forgotPassword.title')"
    :description="$t(submitted ? 'forgotPassword.successMessage' : 'forgotPassword.description')"
  >
    <q-form v-if="!submitted" class="auth-form" @submit="handleSubmit">
      <q-input
        v-model.trim="email"
        type="email"
        autocomplete="email"
        autocapitalize="off"
        spellcheck="false"
        :label="$t('auth.emailLabel')"
        outlined
        dark
        lazy-rules
        hide-bottom-space
        :disable="loading"
        :rules="[(val) => !!val || $t('auth.emailRequired')]"
      >
        <template #prepend><q-icon name="mdi-email-outline" /></template>
      </q-input>
      <q-btn
        type="submit"
        class="auth-primary"
        unelevated
        :loading="loading"
        :label="$t('forgotPassword.sendButton')"
      />
    </q-form>
  </AuthFrame>
</template>

<script setup>
import { ref } from 'vue'
import { forgotPassword } from 'src/features/auth/authService'
import AuthFrame from './AuthFrame.vue'

const email = ref('')
const loading = ref(false)
const submitted = ref(false)

async function handleSubmit() {
  if (loading.value || submitted.value) return
  loading.value = true
  try {
    await forgotPassword(email.value)
  } catch {
    // Keep the response identical regardless of whether the account exists.
  } finally {
    submitted.value = true
    loading.value = false
  }
}
</script>
