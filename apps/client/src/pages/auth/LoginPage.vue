<template>
  <q-page class="flex flex-center login-page">
    <div class="login-wrapper q-pa-md">
      <StreamarrBrand class="justify-center" />
      <h1 class="text-center text-h4 q-my-lg text-white">{{ $t('auth.loginTitle') }}</h1>

      <q-card dark class="login-card">
        <q-card-section class="no-padding">
          <div class="login-columns">
            <!-- Login Form (left) -->
            <div class="form-column q-pa-xl">
              <FormBanner v-if="error" :message="error" />

              <!-- Local Login Form -->
              <q-form
                v-if="authStore.localAuthEnabled !== false"
                @submit="handleLocalLogin"
                class="q-gutter-y-md"
              >
                <q-input
                  v-show="showServerUrl"
                  v-model="serverUrl"
                  type="url"
                  :label="$t('auth.serverAddressLabel')"
                  outlined
                  dark
                  dense
                  :disable="loading"
                  :rules="
                    showServerUrl
                      ? [
                          (val) => !!val || $t('auth.serverAddressRequired'),
                          (val) => isValidUrl(val) || $t('auth.serverAddressInvalid'),
                        ]
                      : []
                  "
                  placeholder="https://streamarr.example.com"
                >
                  <template v-slot:prepend>
                    <q-icon name="mdi-server" />
                  </template>
                </q-input>

                <q-input
                  v-model="email"
                  type="email"
                  :label="$t('auth.emailLabel')"
                  outlined
                  dark
                  dense
                  :disable="loading"
                  :rules="[(val) => !!val || $t('auth.emailRequired')]"
                >
                  <template v-slot:prepend>
                    <q-icon name="mdi-at" />
                  </template>
                </q-input>

                <q-input
                  v-model="password"
                  type="password"
                  :label="$t('auth.passwordLabel')"
                  outlined
                  dark
                  dense
                  :disable="loading"
                  :rules="[(val) => !!val || $t('auth.passwordRequired')]"
                >
                  <template v-slot:prepend>
                    <q-icon name="mdi-lock" />
                  </template>
                </q-input>

                <q-btn
                  type="submit"
                  color="primary"
                  size="lg"
                  class="full-width"
                  :loading="loading"
                  :disable="loading"
                  icon="mdi-login"
                  :label="$t('auth.loginButton')"
                />

                <div v-if="!showServerUrl" class="text-center">
                  <q-btn
                    flat
                    dense
                    size="sm"
                    color="grey-5"
                    icon="mdi-server-network"
                    :label="$t('auth.useOtherServer')"
                    :disable="loading"
                    @click="showServerUrl = true"
                  />
                </div>
              </q-form>

              <!-- OIDC Login (if enabled) -->
              <div v-if="authStore.oidcEnabled" class="q-mt-lg">
                <q-separator dark class="q-my-md" />

                <q-btn
                  @click="handleOidcLogin"
                  color="secondary"
                  size="lg"
                  class="full-width"
                  :loading="oidcLoading"
                  :disable="oidcLoading"
                  icon="mdi-login"
                  :label="$t('auth.oidcLoginButton')"
                  outline
                />

                <div class="text-center q-mt-md">
                  <p class="text-grey-4 text-caption">
                    {{ $t('auth.oidcRedirectNote') }}
                  </p>
                </div>
              </div>
              <q-btn
                v-if="qrAvailable"
                flat
                no-caps
                class="full-width q-mt-md"
                color="grey-4"
                icon="mdi-qrcode"
                :aria-expanded="showQr"
                :label="$t(showQr ? 'auth.hideQr' : 'auth.showQr')"
                @click="showQr = !showQr"
              />
            </div>

            <!-- Divider -->
            <template v-if="qrAvailable && showQr">
              <q-separator dark class="col-divider" />
              <div class="qr-column flex flex-center q-px-lg q-py-xl">
                <PairingCode :login="handleQrLogin" />
              </div>
            </template>
          </div>
        </q-card-section>
      </q-card>

      <div class="text-center q-mt-lg q-gutter-md bottom-links">
        <q-btn
          v-if="authStore.localAuthEnabled !== false"
          flat
          color="grey-4"
          icon="mdi-account-plus"
          :label="$t('auth.registerLink')"
          @click="$router.push('/register')"
        />
        <q-btn
          v-if="authStore.localAuthEnabled !== false"
          flat
          color="grey-4"
          icon="mdi-lock-question"
          :label="$t('auth.forgotPassword')"
          @click="$router.push('/auth/forgot-password')"
        />
      </div>
    </div>
  </q-page>
</template>

<script>
import { computed, defineComponent, ref, onMounted } from 'vue'
import { useRouter, useRoute } from 'vue-router'
import { useAuthStore } from 'src/stores/auth'
import { useI18n } from 'vue-i18n'
import axios from 'axios'
import { getConfiguredServerUrl, isNativePlatform, setServerUrl } from 'src/utils/authStorage'
import { isServerAddress } from 'src/utils/serverAddress'
import { isDesktopApp } from 'src/utils/desktopPlatform'
import { selectPairingProfile } from 'src/utils/desktopConnection'
import PairingCode from 'src/components/PairingCode.vue'
import { sanitizeRedirect } from 'src/utils/redirect'
import FormBanner from 'src/components/FormBanner.vue'
import StreamarrBrand from 'src/components/StreamarrBrand.vue'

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
  components: { FormBanner, PairingCode, StreamarrBrand },
  setup() {
    const router = useRouter()
    const route = useRoute()
    const authStore = useAuthStore()
    const { t } = useI18n()

    const loading = ref(false)
    const oidcLoading = ref(false)
    const error = ref('')
    const serverUrl = ref(getConfiguredServerUrl())
    const serverUrlLocked = ref(false)
    const serverUrlSource = ref(null) // 'origin' | 'qr'
    // Show the server URL field only when there's no known server yet
    const showServerUrl = ref(!serverUrl.value)
    const email = ref('')
    const password = ref('')
    // On a fresh app the signed-in scanner supplies the registered server address.
    const qrAvailable = computed(
      () =>
        authStore.qrLoginEnabled || (!serverUrl.value && (isNativePlatform() || isDesktopApp())),
    )
    const showQr = ref(
      (isDesktopApp() && !serverUrl.value) ||
        /SmartTV|Smart-TV|Android TV|HbbTV|Tizen|webOS/i.test(navigator.userAgent),
    )

    const lockServerUrl = (url, source = 'manual') => {
      const normalized = url.replace(/\/+$/, '')
      serverUrl.value = normalized
      serverUrlLocked.value = true
      serverUrlSource.value = source
      showServerUrl.value = false
      setServerUrl(normalized)
    }

    const isValidUrl = (value) => {
      return isServerAddress(value, { requireHttps: isNativePlatform() || isDesktopApp() })
    }

    const prepareLoginServer = async () => {
      if (!isValidUrl(serverUrl.value)) {
        error.value = t('auth.serverAddressInvalid')
        return false
      }
      if (isDesktopApp()) await selectPairingProfile(serverUrl.value.replace(/\/+$/, ''))
      lockServerUrl(serverUrl.value)
      return true
    }

    const handleLocalLogin = async () => {
      try {
        showQr.value = false
        loading.value = true
        error.value = ''

        if (!(await prepareLoginServer())) return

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
      try {
        showQr.value = false
        oidcLoading.value = true
        error.value = ''

        if ((isDesktopApp() || isNativePlatform()) && !(await prepareLoginServer())) return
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
      const previous = getConfiguredServerUrl()
      let rollback
      try {
        if (!isValidUrl(server)) throw new Error(t('auth.serverAddressInvalid'))
        if (isDesktopApp()) rollback = await selectPairingProfile(server)
        setServerUrl(server)
        await authStore.qrLogin(grant, verifier)
      } catch (e) {
        setServerUrl(previous)
        await rollback?.()
        throw e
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

      // ── 1. Probe current origin ──────────────────────────────────────────
      // If the page is served from the same host as the backend, detect and
      // lock the server URL automatically (no need for manual entry or QR scan).
      const probeCurrentOrigin = async () => {
        try {
          const res = await axios.get(`${window.location.origin}/api/auth/status`, {
            timeout: 3000,
            // Accept only JSON – if the SPA serves its own index.html the
            // content-type will be text/html, which we treat as "no backend".
            headers: { Accept: 'application/json' },
          })
          // Verify the response is actually JSON (not the SPA's index.html)
          const ct = res.headers?.['content-type'] || ''
          if (ct.includes('application/json') && !serverUrlLocked.value) {
            lockServerUrl(window.location.origin, 'origin')
          }
        } catch (e) {
          // HTTP error responses from the real backend carry JSON content-type
          const ct = e.response?.headers?.['content-type'] || ''
          if (e.response && ct.includes('application/json') && !serverUrlLocked.value) {
            lockServerUrl(window.location.origin, 'origin')
          }
          // Otherwise: network error, timeout, or SPA HTML → no backend here
        }
      }
      if (!isNativePlatform() && !isDesktopApp()) probeCurrentOrigin()
    })

    return {
      loading,
      oidcLoading,
      error,
      serverUrl,
      serverUrlLocked,
      serverUrlSource,
      showServerUrl,
      email,
      password,
      showQr,
      qrAvailable,
      handleQrLogin,
      authStore,
      handleLocalLogin,
      handleOidcLogin,
      isValidUrl,
    }
  },
})
</script>

<style lang="scss" scoped>
@import 'src/css/auth-layout';

.login-wrapper {
  width: 100%;
  max-width: 860px;
}

.login-card {
  border-radius: 12px;
  overflow: hidden;
}

.login-columns {
  display: flex;
  flex-direction: row;
  align-items: stretch;
}

.form-column {
  flex: 1 1 0;
  min-width: 0;
  display: flex;
  flex-direction: column;
  justify-content: center;
}

.col-divider {
  /* vertical by default on wide screens */
  width: 1px;
  min-width: 1px;
  height: auto;
  align-self: stretch;
}

.qr-column {
  background: rgba(255, 255, 255, 0.02);
  min-width: 260px;
  width: 280px;
  flex-shrink: 0;
}

@media (max-width: 599px) {
  .login-columns {
    flex-direction: column;
  }

  .col-divider {
    width: auto;
    min-width: 0;
    height: 1px;
    min-height: 1px;
    align-self: stretch;
  }

  .qr-column {
    width: 100%;
    min-width: 0;
  }

  .bottom-links {
    margin-bottom: 48px;
  }
}
</style>
