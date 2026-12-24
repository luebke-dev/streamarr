<template>
  <q-btn
    v-if="auth.isAuthenticated"
    round
    flat
    no-caps
    class="account-button"
    to="/settings"
    :aria-label="label"
  >
    <UserAvatar :user="auth.user" size="34px" />
    <q-tooltip>{{ label }}</q-tooltip>
  </q-btn>
  <q-btn
    v-else
    flat
    dense
    no-caps
    icon="mdi-login"
    :label="$t('userMenu.login')"
    class="text-white"
    :to="auth.oidcEnabled ? undefined : '/auth/login'"
    @click="login"
  />
</template>

<script setup>
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { useAuthStore } from 'src/shared/session/auth'
import { getDisplayName } from 'src/shared/utils/userDisplay'
import { logger } from 'src/shared/utils/logger'
import UserAvatar from 'src/shared/components/UserAvatar.vue'

const auth = useAuthStore()
const { t } = useI18n()
async function login() {
  if (!auth.oidcEnabled) return
  try {
    await auth.login()
  } catch (error) {
    logger.error('Login error:', error)
  }
}
const label = computed(() => {
  const title = t('userMenu.settings')
  const name = auth.user && getDisplayName(auth.user, auth.user.username || '')
  return name ? title + ' · ' + name : title
})
</script>

<style scoped>
.account-button {
  padding: 4px;
  min-width: 44px;
  min-height: 44px;
}
.account-button:focus-visible {
  outline: 2px solid var(--streamarr-primary-ink, #82bcff);
  outline-offset: 1px;
}
</style>
