<template>
  <AuthFrame :title="$t(showServerUrl ? 'auth.chooseServer' : 'auth.loginTitle')">
    <template #context>
      <q-btn
        v-if="!showServerUrl && serverHost"
        class="server-button"
        flat
        no-caps
        icon="mdi-server-network"
        icon-right="mdi-chevron-down"
        :aria-label="$t('auth.useOtherServer') + ' · ' + serverHost"
        :disable="loading || oidcLoading"
        @click="editServer"
      >
        <span class="ellipsis">{{ serverHost }}</span>
        <q-tooltip>{{ $t('auth.useOtherServer') }}</q-tooltip>
      </q-btn>
    </template>

    <p v-if="error" class="auth-error" role="alert">
      <q-icon name="mdi-alert-circle-outline" size="20px" />{{ error }}
    </p>

    <q-form v-if="showServerUrl" class="auth-form" @submit="connectServer">
      <q-input
        v-model.trim="serverUrl"
        type="url"
        :label="$t('auth.serverAddressLabel')"
        outlined
        dark
        lazy-rules
        hide-bottom-space
        autocomplete="url"
        autocapitalize="off"
        spellcheck="false"
        :disable="loading"
        :rules="[
          (val) => !!val || $t('auth.serverAddressRequired'),
          (val) => isValidUrl(val) || $t('auth.serverAddressInvalid'),
        ]"
        placeholder="https://streamarr.example.com"
      >
        <template #prepend><q-icon name="mdi-server-network" /></template>
      </q-input>
      <q-btn
        type="submit"
        class="auth-primary"
        unelevated
        :loading="loading"
        :label="$t('auth.connectServer')"
      />
      <q-btn
        v-if="selectedServer"
        flat
        class="auth-link"
        no-caps
        type="button"
        :label="$t('common.cancel')"
        :disable="loading"
        @click="cancelServerChange"
      />
    </q-form>

    <template v-else>
      <q-form
        v-if="authStore.localAuthEnabled !== false"
        class="auth-form"
        @submit="handleLocalLogin"
      >
        <q-input
          v-model.trim="email"
          type="email"
          autocomplete="username"
          autocapitalize="off"
          spellcheck="false"
          :label="$t('auth.emailLabel')"
          outlined
          dark
          lazy-rules
          hide-bottom-space
          :disable="loading"
          :rules="[
            (val) => !!val || $t('auth.emailRequired'),
            (val) => isValidEmail(val) || $t('auth.invalidEmail'),
          ]"
        >
          <template #prepend><q-icon name="mdi-email-outline" /></template>
        </q-input>
        <PasswordField
          v-model="password"
          autocomplete="current-password"
          :label="$t('auth.passwordLabel')"
          lazy-rules
          hide-bottom-space
          :disable="loading"
          :rules="[(val) => !!val || $t('auth.passwordRequired')]"
        >
          <template #prepend><q-icon name="mdi-lock-outline" /></template>
        </PasswordField>
        <q-btn
          class="auth-link forgot-link"
          flat
          no-caps
          :label="$t('auth.forgotPassword')"
          to="/auth/forgot-password"
        />
        <q-btn
          type="submit"
          class="auth-primary"
          unelevated
          :loading="loading"
          :label="$t('auth.loginButton')"
        />
      </q-form>

      <q-btn
        v-if="authStore.oidcEnabled"
        :class="authStore.localAuthEnabled ? 'auth-alternative q-mt-md' : 'auth-primary'"
        :flat="authStore.localAuthEnabled"
        unelevated
        :loading="oidcLoading"
        :disable="loading"
        icon="mdi-openid"
        :label="$t('auth.oidcLoginButton')"
        @click="handleOidcLogin"
      />
    </template>

    <template v-if="qrAvailable">
      <div
        v-if="showServerUrl || authStore.oidcEnabled || authStore.localAuthEnabled"
        class="auth-divider"
      >
        {{ $t('auth.or') }}
      </div>
      <q-btn
        flat
        class="auth-alternative"
        :icon="showQr ? 'mdi-chevron-up' : 'mdi-qrcode'"
        :disable="loading || oidcLoading"
        :aria-expanded="showQr"
        :label="$t(showQr ? 'auth.hideQr' : 'auth.showQr')"
        @click="toggleQr"
      />
      <div v-if="showQr" ref="qrPanel" class="row justify-center q-mt-md">
        <PairingCode :login="handleQrLogin" />
      </div>
    </template>
    <template #footer>
      <div v-if="!showServerUrl && authStore.openRegistration">
        {{ $t('auth.noAccount') }}
        <q-btn flat no-caps class="auth-link" :label="$t('auth.registerLink')" to="/register" />
      </div>
      <div v-if="$q.platform.is.mobile || $q.platform.is.capacitor" class="controller-action">
        <QrScanner icon="mdi-gamepad-variant-outline" align="center" />
      </div>
    </template>
  </AuthFrame>
</template>

<script>
import { computed, defineComponent, nextTick, ref, onMounted } from 'vue'
import { useRouter, useRoute } from 'vue-router'
import { useAuthStore } from 'src/shared/session/auth'
import { useI18n } from 'vue-i18n'
import { hasLocalServer } from 'src/shared/api/serverDiscovery'
import { getConfiguredServerUrl, isNativePlatform, setServerUrl } from 'src/platform/authStorage'
import { isValidEmail } from 'src/shared/utils/email'
import { isServerAddress } from 'src/shared/utils/serverAddress'
import { isDesktopApp } from 'src/platform/runtime'
import { selectPairingProfile } from 'src/platform/desktop/desktopConnection'
import QrScanner from 'src/features/devices/QrScanner.vue'
import PairingCode from 'src/features/auth/PairingCode.vue'
import { sanitizeRedirect } from 'src/shared/navigation/redirect'
import PasswordField from 'src/shared/components/PasswordField.vue'
import AuthFrame from './AuthFrame.vue'

// Axios errors include the posted credentials. Only use the HTTP status
// here. The auth store already records the status for failed sign-ins.
const loginErrors = {
  401: 'auth.invalidCredentials',
  403: 'auth.verifyBeforeLogin',
  429: 'auth.loginRateLimited',
  501: 'auth.localLoginDisabled',
}

export default defineComponent({
  name: 'LoginPage',
  components: { AuthFrame, PairingCode, PasswordField, QrScanner },
  setup() {
    const router = useRouter()
    const route = useRoute()
    const authStore = useAuthStore()
    const { t } = useI18n()

    const loading = ref(false)
    const oidcLoading = ref(false)
    const error = ref('')
    const packaged = isNativePlatform() || isDesktopApp()
    const selectedServer = ref(getConfiguredServerUrl())
    const serverUrl = ref(selectedServer.value)
    const isValidUrl = (value) => isServerAddress(value, { requireHttps: packaged })
    const serverHost = computed(() =>
      isValidUrl(selectedServer.value) ? new URL(selectedServer.value).host : '',
    )
    const showServerUrl = ref(!selectedServer.value && packaged)
    const qrPanel = ref(null)
    const email = ref('')
    const password = ref('')
    // On a fresh app the signed-in scanner supplies the registered server address.
    const qrAvailable = computed(() => (showServerUrl.value ? packaged : authStore.qrLoginEnabled))
    const showQr = ref(
      (isDesktopApp() && !serverUrl.value) ||
        /SmartTV|Smart-TV|Android TV|HbbTV|Tizen|webOS/i.test(navigator.userAgent),
    )

    async function toggleQr() {
      showQr.value = !showQr.value
      if (showQr.value) {
        await nextTick()
        qrPanel.value?.scrollIntoView?.({ block: 'nearest' })
      }
    }

    function editServer() {
      showQr.value = false
      email.value = password.value = error.value = ''
      showServerUrl.value = true
    }

    function cancelServerChange() {
      serverUrl.value = selectedServer.value
      showServerUrl.value = false
      error.value = ''
    }

    // Only keep the new server after the status check or QR exchange succeeds.
    async function withServer(server, connect) {
      if (!isValidUrl(server)) throw new Error(t('auth.serverAddressInvalid'))
      const previous = getConfiguredServerUrl()
      let rollback
      try {
        if (isDesktopApp()) rollback = await selectPairingProfile(server)
        setServerUrl(server)
        await connect()
        selectedServer.value = server
        serverUrl.value = server
      } catch (e) {
        setServerUrl(previous)
        await rollback?.()
        throw e
      }
    }

    const connectServer = async () => {
      if (loading.value || oidcLoading.value) return
      error.value = ''
      showQr.value = false
      loading.value = true
      try {
        await withServer(serverUrl.value.replace(/\/+$/, ''), () =>
          authStore.fetchAuthStatus({ strict: true }),
        )
        showServerUrl.value = false
      } catch {
        error.value = t('auth.loginOffline')
      } finally {
        loading.value = false
      }
    }

    function readyToSignIn() {
      if (loading.value || oidcLoading.value) return false
      if (!isValidUrl(serverUrl.value) || serverUrl.value !== selectedServer.value) {
        error.value = t('auth.serverAddressInvalid')
        return false
      }
      showQr.value = false
      error.value = ''
      return true
    }

    const handleLocalLogin = async () => {
      if (!readyToSignIn()) return
      try {
        loading.value = true

        await authStore.localLogin(email.value, password.value)

        const redirect = sanitizeRedirect(route.query.redirect)
        router.push(redirect)
      } catch (err) {
        error.value = t(
          !err.response && (err.request || err.code === 'ERR_NETWORK')
            ? 'auth.loginOffline'
            : loginErrors[err.response?.status] || 'auth.loginFailed',
        )
      } finally {
        loading.value = false
      }
    }

    const handleOidcLogin = async () => {
      if (!readyToSignIn()) return
      try {
        oidcLoading.value = true
        await authStore.login(route.query.redirect || '/')
      } catch {
        error.value = t('auth.oidcLoginFailed')
      } finally {
        oidcLoading.value = false
      }
    }

    const handleQrLogin = async ({ server, grant, verifier }) => {
      if (loading.value || oidcLoading.value) throw new Error('Sign-in in progress')
      loading.value = true
      try {
        await withServer(server, () => authStore.qrLogin(grant, verifier))
      } finally {
        loading.value = false
      }
      await router.push(sanitizeRedirect(route.query.redirect))
    }

    onMounted(async () => {
      // Initialize auth store to check OIDC availability
      await authStore.initialize()

      // Check if user is already authenticated
      if (authStore.isAuthenticated) {
        const redirect = sanitizeRedirect(route.query.redirect)
        router.push(redirect)
        return
      }

      // Check for error in query params
      if (route.query.error) {
        error.value = route.query.error_description || route.query.error
      }

      if (!packaged && !selectedServer.value) {
        if (await hasLocalServer()) {
          selectedServer.value = serverUrl.value = window.location.origin
          setServerUrl(window.location.origin)
        } else {
          showServerUrl.value = true
        }
      }
    })

    return {
      loading,
      oidcLoading,
      error,
      serverUrl,
      serverHost,
      selectedServer,
      editServer,
      cancelServerChange,
      qrPanel,
      toggleQr,
      connectServer,
      showServerUrl,
      email,
      password,
      showQr,
      qrAvailable,
      handleQrLogin,
      authStore,
      handleLocalLogin,
      handleOidcLogin,
      isValidEmail,
      isValidUrl,
    }
  },
})
</script>

<style scoped>
.server-button {
  max-width: 100%;
  margin: 6px 0 -7px -8px;
  padding: 4px 8px;
  font-size: 0.95rem;
  font-weight: 400;
  color: var(--auth-muted);
}
.server-button :deep(.q-btn__content) {
  gap: 7px;
  flex-wrap: nowrap;
  min-width: 0;
}
.server-button :deep(.q-icon) {
  font-size: 19px;
}
.forgot-link {
  justify-self: end;
  margin: -10px -6px -4px 0;
}
.auth-divider {
  display: flex;
  gap: 16px;
  align-items: center;
  font-size: 0.875rem;
  color: var(--auth-muted);
  margin: 18px 0;
}
.auth-divider::before,
.auth-divider::after {
  content: '';
  height: 1px;
  background: #ffffff24;
  flex: 1;
}
.controller-action {
  margin-top: 12px;
}
</style>
