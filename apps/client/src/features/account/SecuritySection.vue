<template>
  <div class="q-mb-lg">
    <q-card flat bordered class="q-mb-md">
      <q-card-section>
        <div class="text-h6 q-mb-md">
          <q-icon name="mdi-lock" class="q-mr-sm" />
          {{ $t('settings.changePassword') }}
        </div>

        <div class="text-body2 text-grey-6 q-mb-md">
          {{ $t('settings.changePasswordDescription') }}
        </div>

        <FormBanner
          v-if="account.oidc_linked"
          type="info"
          :message="$t('settings.oidcPasswordInfo')"
          no-margin
          class="q-mb-md"
        />

        <q-form v-else @submit="changePassword" class="q-gutter-md">
          <PasswordField
            v-model="currentPassword"
            autocomplete="current-password"
            :label="$t('settings.currentPassword')"
            :rules="[(val) => !!val || $t('settings.currentPasswordRequired')]"
          />
          <PasswordPairField
            v-model="newPassword"
            v-model:confirm="confirmPassword"
            :password-label="$t('settings.newPassword')"
            :confirm-label="$t('settings.confirmPassword')"
            :messages="{
              required: $t('settings.newPasswordRequired'),
              minLength: $t('settings.passwordMinLength'),
              confirmRequired: $t('settings.confirmPasswordRequired'),
              mismatch: $t('settings.passwordMismatch'),
            }"
          />
          <q-btn
            no-caps
            type="submit"
            color="primary"
            icon="mdi-lock-reset"
            :label="$t('settings.changePasswordBtn')"
            :loading="changingPassword"
          />
        </q-form>
      </q-card-section>
    </q-card>

    <!-- Danger Zone -->
    <q-card flat bordered class="border-negative">
      <q-card-section class="text-negative q-pb-none">
        <div class="text-h6">
          <q-icon name="mdi-delete-outline" class="q-mr-sm" />
          {{ $t('settings.deleteAccount') }}
        </div>
      </q-card-section>
      <q-card-section>
        <div class="text-body2 text-grey-7 q-mb-md">
          {{ $t('settings.dangerZoneDescription') }}
        </div>
        <q-btn
          no-caps
          outline
          color="negative"
          icon="mdi-delete-forever"
          :label="$t('settings.deleteAccount')"
          @click="confirmDeleteAccount"
        />
      </q-card-section>
    </q-card>
  </div>
</template>

<script setup>
import { ref } from 'vue'
import { Dialog, Notify } from 'quasar'
import { useI18n } from 'vue-i18n'
import FormBanner from 'src/shared/components/FormBanner.vue'
import PasswordField from 'src/shared/components/PasswordField.vue'
import PasswordPairField from 'src/shared/components/PasswordPairField.vue'
import { useAuthStore } from 'src/shared/session/auth'
import { deleteUser, updateUserPassword } from 'src/shared/session/userApi'

const props = defineProps({ account: { type: Object, required: true } })
const emit = defineEmits(['password-changed'])
const { t } = useI18n()
const authStore = useAuthStore()
const currentPassword = ref('')
const newPassword = ref('')
const confirmPassword = ref('')
const changingPassword = ref(false)

function isCurrent(owner) {
  return !!owner && authStore.user?.guid === owner && props.account.guid === owner
}

async function changePassword() {
  const owner = props.account.guid
  if (changingPassword.value || props.account.oidc_linked || !isCurrent(owner)) return
  changingPassword.value = true
  try {
    await updateUserPassword(owner, {
      current_password: currentPassword.value,
      new_password: newPassword.value,
    })
    currentPassword.value = newPassword.value = confirmPassword.value = ''
    if (!isCurrent(owner)) return
    Notify.create({ type: 'positive', message: t('settings.passwordChanged') })
    emit('password-changed')
  } catch {
    if (isCurrent(owner))
      Notify.create({ type: 'negative', message: t('settings.passwordChangeError') })
  } finally {
    changingPassword.value = false
  }
}

function confirmDeleteAccount() {
  const owner = props.account.guid
  Dialog.create({
    title: t('settings.deleteAccountTitle'),
    message: t('settings.deleteAccountMessage'),
    cancel: {
      flat: true,
      label: t('common.cancel'),
    },
    ok: {
      flat: true,
      label: t('settings.deleteAccountConfirm'),
      color: 'negative',
    },
    persistent: true,
  }).onOk(async () => {
    if (!isCurrent(owner)) return
    try {
      await deleteUser(owner)
      if (isCurrent(owner)) await authStore.logout()
    } catch {
      if (!isCurrent(owner)) return
      Dialog.create({
        title: t('settings.deleteAccountTitle'),
        message: t('settings.deleteAccountError'),
      })
    }
  })
}
</script>

<style scoped>
.border-negative {
  border-color: #fa707040;
}
</style>
