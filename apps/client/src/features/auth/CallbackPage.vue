<template>
  <AuthFrame
    :title="
      $t(loading ? 'callback.processing' : error ? 'callback.loginFailed' : 'callback.loginSuccess')
    "
  >
    <div v-if="loading" role="status"><q-spinner size="26px" /></div>
    <template v-else-if="error">
      <p class="auth-error" role="alert">{{ error }}</p>
      <q-btn class="auth-primary" unelevated :label="$t('callback.retry')" @click="retryLogin" />
    </template>
    <p v-else class="auth-description" role="status">{{ $t('callback.redirecting') }}</p>
    <template #footer>
      <q-btn
        v-if="error"
        class="auth-link"
        flat
        no-caps
        to="/"
        :label="$t('callback.backToHome')"
      />
    </template>
  </AuthFrame>
</template>

<script>
import { defineComponent, ref, onMounted, onUnmounted } from 'vue'
import { useRouter, useRoute } from 'vue-router'
import { useAuthStore } from 'src/shared/session/auth'
import { useI18n } from 'vue-i18n'
import AuthFrame from './AuthFrame.vue'
import { buildServerUrl } from 'src/platform/authStorage'
import { sanitizeRedirect } from 'src/shared/navigation/redirect'

export default defineComponent({
  name: 'CallbackPage',
  components: { AuthFrame },
  setup() {
    const router = useRouter()
    const route = useRoute()
    const authStore = useAuthStore()
    const { t } = useI18n()

    const loading = ref(true)
    const error = ref('')
    const redirectTimer = ref(null)

    const handleCallback = async () => {
      try {
        loading.value = true
        error.value = ''

        // Check for error in URL params
        if (route.query.error) {
          throw new Error(route.query.error_description || route.query.error)
        }

        // Compatibility path: older OIDC provider configs may still redirect
        // directly to the frontend /auth/callback with code/state. Hand that
        // authorization response to the backend callback, which verifies state
        // and exchanges the code for streamarr tokens.
        if (
          route.query.code &&
          route.query.state &&
          !window.location.hash.includes('access_token')
        ) {
          const { url: callbackUrl, toHref } = buildServerUrl('/api/auth/callback')
          callbackUrl.search = window.location.search
          window.location.href = toHref()
          return
        }

        // Handle the OIDC callback
        await authStore.handleLoginCallback()

        // Redirect to intended page or home
        const redirectTo = sanitizeRedirect(route.query.return_to || route.query.state)
        redirectTimer.value = setTimeout(() => {
          router.push(redirectTo)
        }, 1500)
      } catch (err) {
        error.value = err.message || t('callback.unknownError')
      } finally {
        loading.value = false
      }
    }

    const retryLogin = () => {
      router.push('/auth/login')
    }

    onMounted(() => {
      handleCallback()
    })

    onUnmounted(() => {
      if (redirectTimer.value) clearTimeout(redirectTimer.value)
    })

    return {
      loading,
      error,
      retryLogin,
    }
  },
})
</script>

<style scoped>
.q-page {
  background: linear-gradient(135deg, #667eea 0%, #764ba2 100%);
  min-height: 100vh;
}
</style>
