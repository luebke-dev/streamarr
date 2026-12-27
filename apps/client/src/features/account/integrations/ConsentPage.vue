<template>
  <q-page class="authorize-page">
    <q-card flat class="consent-panel" role="main" aria-labelledby="grant-heading">
      <q-card-section class="q-pa-lg">
        <div class="brand-lockup">
          <img src="/icons/favicon-96x96.png" alt="Streamarr" width="46" height="46" />
          <q-icon name="mdi-link-variant" size="22px" color="grey-6" />
          <q-icon
            :name="mcp ? 'mdi-connection' : 'mdi-home-assistant'"
            size="38px"
            color="primary"
          />
        </div>
        <h1 id="grant-heading" class="text-h5 q-mt-md q-mb-xs text-weight-medium">
          {{ t(done || (problem ? 'integrations.unavailable' : 'integrations.connect')) }}
        </h1>
        <template v-if="done || problem">
          <p class="text-grey-4 q-mt-sm" :role="problem ? 'alert' : 'status'">
            {{ t(problem || 'integrations.returnToClient') }}
          </p>
          <q-btn
            no-caps
            flat
            icon="mdi-connection"
            :label="t('settings.integrations')"
            to="/settings?section=integrations"
          />
        </template>
        <q-linear-progress v-else-if="loading" indeterminate class="q-mt-lg" />
        <q-form v-else-if="!request" @submit="enterCode">
          <p class="text-grey-4 q-mb-md">{{ t('integrations.codeHint') }}</p>
          <q-input
            v-model="manual"
            outlined
            autofocus
            :label="t('integrations.code')"
            maxlength="14"
            autocapitalize="characters"
            autocomplete="one-time-code"
          />
          <q-btn
            no-caps
            unelevated
            class="full-width q-mt-lg"
            color="primary"
            :disable="!pairingCode(manual)"
            type="submit"
            :label="t('integrations.check')"
          />
        </q-form>
        <template v-else>
          <div class="text-grey-5 account">{{ account }} · {{ request.server }}</div>
          <section class="client-summary">
            <h2 class="text-h6 q-ma-none">{{ request.name }}</h2>
            <template v-if="mcp">
              <code>{{ request.redirect_uri }}</code>
              <p>{{ t('integrations.checkMcp') }}</p>
            </template>
            <template v-else>
              <div class="device-code">{{ request.user_code }}</div>
              <p>{{ t('integrations.checkCode') }}</p>
            </template>
          </section>
          <h2 class="text-subtitle1 q-my-none text-weight-medium">
            {{ t('integrations.permissions') }}
          </h2>
          <IntegrationScopes
            v-model="selected"
            :scopes="request.scopes"
            :required="request.required"
            :disabled="saving"
            :personal-api="!mcp"
          />
        </template>
      </q-card-section>
      <q-card-actions v-if="request && !done && !problem" class="actions">
        <q-btn
          no-caps
          flat
          :label="t('integrations.deny')"
          :disable="saving"
          @click="decide(false)"
        />
        <q-btn
          no-caps
          unelevated
          color="primary"
          :label="t('integrations.allow')"
          :loading="saving"
          @click="decide(true)"
        />
      </q-card-actions>
    </q-card>
  </q-page>
</template>

<script setup>
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { useRoute, useRouter } from 'vue-router'
import { useAuthStore } from 'src/shared/session/auth'
import IntegrationScopes from './IntegrationScopes.vue'
import { checkedCallback, pairingCode } from './consent'
import { consentRequest, decideRequest } from './integrationService'

const { t } = useI18n()
const auth = useAuthStore()
const route = useRoute()
const router = useRouter()
const request = ref(null)
const problem = ref('')
const done = ref('')
const loading = ref(false)
const saving = ref(false)
const selected = ref([])
const manual = ref('')
const account = computed(() => auth.user?.email || auth.user?.preferred_username || '')
const mcp = computed(() => request.value?.kind === 'mcp')
let generation = 0

watch(
  () => route.query.request,
  async (handle) => {
    const id = ++generation
    request.value = null
    done.value = problem.value = ''
    saving.value = loading.value = false
    if (!handle) return
    if (typeof handle !== 'string' || !/^[a-zA-Z0-9_-]{8,80}$/.test(handle)) {
      problem.value = 'integrations.expired'
      return
    }
    loading.value = true
    try {
      const approval = await consentRequest(handle)
      if (generation !== id) return
      selected.value = [...approval.required]
      request.value = approval
    } catch (error) {
      if (generation !== id) return
      problem.value =
        error.response?.status === 403 ? 'integrations.blocked' : 'integrations.expired'
    } finally {
      if (generation === id) loading.value = false
    }
  },
  { immediate: true },
)

function enterCode() {
  const code = pairingCode(manual.value)
  if (code) router.replace({ path: '/integrations/authorize', query: { request: code } })
}

async function decide(approve) {
  if (saving.value || !request.value || done.value) return
  const id = generation
  saving.value = true
  try {
    const result = await decideRequest(route.query.request, approve, selected.value)
    if (id !== generation) return
    if (mcp.value) {
      const callback = checkedCallback(result.redirect_uri, request.value.redirect_uri)
      if (!callback) {
        problem.value = 'integrations.invalidCallback'
        return
      }
      window.location.replace(callback)
    }
    done.value = approve ? 'integrations.approved' : 'integrations.declined'
  } catch {
    if (generation === id) problem.value = 'integrations.expired'
  } finally {
    if (generation === id) saving.value = false
  }
}
</script>

<style scoped lang="scss">
.authorize-page {
  display: grid;
  place-items: center;
  padding: max(16px, env(safe-area-inset-top)) 12px max(16px, env(safe-area-inset-bottom));
  background: #070809;
}
.consent-panel {
  width: min(100%, 520px);
  min-width: 0;
  background: #101113;
  border: 1px solid #ffffff1a;
  border-radius: 20px;
}
.brand-lockup {
  display: flex;
  align-items: center;
  gap: 14px;
}
.account,
.client-summary {
  overflow-wrap: anywhere;
}
.client-summary {
  margin: 22px 0;
  background: #ffffff08;
  border: 1px solid #ffffff10;
  border-radius: 14px;
  padding: 14px 16px;
  p {
    color: #c3c6cb;
    margin: 8px 0 0;
    line-height: 1.5;
  }
}
.device-code {
  letter-spacing: 0.1em;
  font-size: 1.625rem;
  font-weight: 600;
}
.actions {
  position: sticky;
  bottom: 0;
  padding: 14px 20px max(14px, env(safe-area-inset-bottom));
  border-top: 1px solid #ffffff14;
  background: #101113;
  > * {
    flex: 1;
  }
}
</style>
