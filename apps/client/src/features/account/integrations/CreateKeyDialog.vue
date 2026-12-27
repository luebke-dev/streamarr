<template>
  <q-dialog
    v-model="open"
    :persistent="saving || !!secret"
    aria-labelledby="create-mcp-title"
    @hide="emit('close')"
  >
    <q-card dark class="key-dialog column no-wrap">
      <q-card-section class="row items-center no-wrap">
        <q-icon name="mdi-key-outline" class="q-mr-sm" size="24px" />
        <h2 id="create-mcp-title" class="text-h6 q-ma-none">
          {{ t(secret ? 'mcp.createdKey' : 'mcp.create') }}
        </h2>
      </q-card-section>
      <q-card-section :key="!!secret" class="scroll q-pt-none">
        <q-btn-toggle
          v-if="!userGuid && access.enabled && !secret"
          v-model="kind"
          no-caps
          spread
          unelevated
          class="q-mb-md"
          color="grey-10"
          toggle-color="primary"
          :disable="saving"
          :options="[
            { value: 'mcp', label: 'MCP' },
            { value: 'api', label: 'API' },
          ]"
        />
        <p v-if="secret" role="status">{{ t('mcp.once') }}</p>
        <p v-else class="text-grey-4">{{ t(apiMode ? 'integrations.keyHint' : 'mcp.hint') }}</p>
        <q-input
          outlined
          readonly
          dense
          hide-bottom-space
          :model-value="endpoint"
          :label="apiMode ? 'REST API' : 'Streamable HTTP'"
          @focus="selectText"
        >
          <template #append>
            <q-btn
              flat
              round
              dense
              icon="mdi-content-copy"
              :aria-label="t('mcp.copyEndpoint')"
              @click="copyValue(endpoint)"
            >
              <q-tooltip>{{ t('mcp.copyEndpoint') }}</q-tooltip>
            </q-btn>
          </template>
        </q-input>
        <p v-if="!endpoint.startsWith('https://')" class="text-warning q-mt-sm">
          {{ t('mcp.https') }}
          <router-link v-if="userGuid && !secret" class="text-primary" to="/admin/settings">
            {{ t('setupGuide.network') }}
          </router-link>
        </p>
        <q-input
          v-if="secret"
          :model-value="secret"
          class="q-mt-md"
          readonly
          outlined
          autogrow
          type="textarea"
          label="Bearer token"
          autocomplete="off"
          spellcheck="false"
          @focus="selectText"
        >
          <template #append>
            <q-btn
              flat
              round
              dense
              icon="mdi-content-copy"
              :aria-label="t('mcp.copyKey')"
              @click="copyValue(secret)"
            >
              <q-tooltip>{{ t('mcp.copyKey') }}</q-tooltip>
            </q-btn>
          </template>
        </q-input>
        <q-form v-else id="create-mcp-key" class="q-mt-md" @submit="issue">
          <q-input
            v-model.trim="name"
            outlined
            dense
            hide-bottom-space
            maxlength="100"
            autocomplete="off"
            :label="t('mcp.name')"
            :disable="saving"
          />
          <q-item-label header class="q-px-none q-pb-xs text-weight-medium">
            {{ t('mcp.grants') }}
          </q-item-label>
          <IntegrationScopes
            v-model="permissions"
            :scopes="available"
            :disabled="saving"
            :personal-api="apiMode"
          />
        </q-form>
      </q-card-section>
      <q-banner v-if="failed" class="text-warning bg-transparent" role="alert">
        {{ t('mcp.failed') }}
      </q-banner>
      <q-card-actions align="right" class="q-px-md q-pb-md">
        <q-btn
          v-if="secret"
          no-caps
          unelevated
          color="primary"
          :label="t('mcp.dismiss')"
          @click="open = false"
        />
        <template v-else>
          <q-btn no-caps flat :disable="saving" :label="t('common.cancel')" @click="open = false" />
          <q-btn
            no-caps
            unelevated
            color="primary"
            type="submit"
            form="create-mcp-key"
            :disable="!name || !permitted"
            :loading="saving"
            :label="t('mcp.create')"
          />
        </template>
      </q-card-actions>
    </q-card>
  </q-dialog>
</template>

<script setup>
import { computed, onScopeDispose, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { useClipboard } from 'src/shared/composables/useClipboard'
import { createApiKey, createMcpKey } from './integrationService'
import IntegrationScopes from './IntegrationScopes.vue'

const props = defineProps({
  userGuid: { type: String, default: null },
  access: { type: Object, required: true },
})
const emit = defineEmits(['issued', 'api-created', 'close'])
const { t } = useI18n()
const { copy } = useClipboard()
const open = ref(true)
const name = ref('')
const permissions = ref([])
const saving = ref(false)
const failed = ref(false)
const secret = ref('')
const kind = ref(props.access.enabled ? 'mcp' : 'api')
const apiMode = computed(() => !props.userGuid && kind.value === 'api')
const permitted = computed(() => apiMode.value || props.access.enabled)
const endpoint = computed(() => (apiMode.value ? props.access.api_endpoint : props.access.endpoint))
const available = computed(() =>
  apiMode.value
    ? props.access.available_scopes.filter((scope) => scope !== 'catalog')
    : (props.access.available_permissions ?? []),
)
watch(kind, () => {
  permissions.value = []
  failed.value = false
})

function selectText(event) {
  event.target.select()
}
function copyValue(value) {
  return copy(value, {
    successMessage: t('adminUserPage.copied'),
    errorMessage: t('adminUserPage.copyFailed'),
  })
}

async function issue() {
  if (!permitted.value || !name.value || saving.value || secret.value || !open.value) return
  saving.value = true
  failed.value = false
  try {
    if (apiMode.value) {
      const token = await createApiKey(name.value, ['catalog', ...permissions.value])
      if (open.value) {
        secret.value = token
        emit('api-created')
      }
      return
    }
    const { key, ...item } = await createMcpKey(props.userGuid, name.value, [...permissions.value])
    if (!open.value) return
    secret.value = key
    emit('issued', item)
  } catch {
    failed.value = true
  } finally {
    saving.value = false
  }
}

onScopeDispose(() => {
  open.value = false
  secret.value = ''
})
</script>

<style scoped lang="scss">
.key-dialog {
  width: min(540px, 94vw);
  border-radius: 16px;
  background: #101113;
  > .scroll {
    min-height: 0;
  }
  .q-item__section--side {
    padding-left: 8px;
  }
  :deep(.q-field__control) {
    border-radius: 10px;
  }
}
</style>
