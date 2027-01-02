<template>
  <div>
    <PasswordPairField
      v-model="password"
      v-model:confirm="confirm"
      class="password-fields"
      compact
      :dense="dense"
      :password-label="label || t('registerPage.password')"
      :confirm-label="t('registerPage.confirmPassword')"
      :min-length="count"
      :require-complexity="complexity"
      :messages="{
        required: t('registerPage.passwordRequired'),
        minLength: t('registerPage.minimumLength', { count }),
        complexity: t('registerPage.passwordComplexity'),
        confirmRequired: t('registerPage.confirmPasswordRequired'),
        mismatch: t('registerPage.passwordsMustMatch'),
      }"
    />
    <div class="text-caption q-mt-sm" style="color: var(--auth-muted, #b2b5bc)">
      {{ t(complexity ? 'registerPage.passwordHint' : 'registerPage.minimumLength', { count }) }}
    </div>
  </div>
</template>

<script setup>
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { useAuthStore } from 'src/shared/session/auth'
import PasswordPairField from 'src/shared/components/PasswordPairField.vue'

defineProps({ label: { type: String, default: '' }, dense: Boolean })
const password = defineModel({ type: String, required: true })
const confirm = defineModel('confirm', { type: String, required: true })
const { t } = useI18n()
const auth = useAuthStore()
const count = computed(() => auth.passwordMinLength || 8)
const complexity = computed(() => auth.passwordComplexity ?? true)
</script>

<style scoped>
.password-fields {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: var(--auth-gap, 16px);
}
</style>
