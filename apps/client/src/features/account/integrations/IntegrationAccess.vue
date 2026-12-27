<template>
  <EntryList
    embedded
    personal
    class="mcp-keys"
    :title="t(userGuid ? 'mcp.title' : 'settings.integrations')"
    :rows="rows"
    :loading="loading"
    :error="error ? t(userGuid ? 'mcp.failed' : 'integrations.failed') : ''"
    :empty-label="
      userGuid ? (access?.enabled === false ? '' : t('mcp.empty')) : t('integrations.empty')
    "
    :add-label="canCreate ? t('mcp.create') : undefined"
    :disable-add="loading || deleting || creating || !!error"
    :no-results="t('searchResultsPage.noResults')"
    :sort-fields="sortFields"
    :sort-label="t(userGuid ? 'mcp.sort' : 'integrations.sort')"
    @add="creating = true"
  >
    <template #header>
      <q-btn v-if="error" flat no-caps :label="t('common.retry')" @click="refresh" />
      <p v-else-if="userGuid && access?.enabled === false" role="status" class="text-warning">
        {{ t('mcp.blocked') }}
      </p>
      <q-btn
        v-else-if="!userGuid"
        icon="mdi-home-assistant"
        :label="t('integrations.enterCode')"
        flat
        no-caps
        to="/integrations/authorize"
        class="q-mb-sm"
      />
    </template>
    <template #default="{ row }">
      <EntryCard :label="row.name" :icon="row.icon">
        <template #caption>
          <q-item-label caption class="text-grey-5 key-usage">
            <span>{{ row.source }}</span>
            <code v-if="row.key_prefix">{{ row.key_prefix }}…</code>
            <span v-if="row.last_used_at"
              >{{ t('mcp.lastUsed') }} · {{ formatDate(row.last_used_at) }}</span
            >
            <span v-else>{{ t('mcp.unused') }}</span>
          </q-item-label>
        </template>
        <template #actions>
          <q-item-section side>
            <q-btn
              flat
              round
              icon="mdi-key-remove"
              color="red-4"
              :disable="deleting || loading"
              :aria-label="t(row.action) + ' · ' + row.name"
              @click="confirmDelete(row)"
            >
              <q-tooltip>{{ t(row.action) }}</q-tooltip>
            </q-btn>
          </q-item-section>
        </template>
        <ul class="grants">
          <li v-for="grant in row.grants" :key="grant">{{ grant }}</li>
        </ul>
      </EntryCard>
    </template>
    <template #dialogs>
      <CreateKeyDialog
        v-if="creating && canCreate"
        :access="access"
        :user-guid="userGuid"
        @issued="access.keys.unshift($event)"
        @api-created="refresh"
        @close="creating = false"
      />
      <ConfirmDeleteDialog
        v-model="showDeleteDialog"
        :confirm-label="t(itemToDelete?.action || 'mcp.revoke')"
        :message="
          t(itemToDelete?.kind ? 'integrations.confirm' : 'mcp.confirm', {
            name: itemToDelete?.name,
          })
        "
        :loading="deleting"
        @confirm="performDelete"
      />
    </template>
  </EntryList>
</template>

<script setup>
import { computed, onDeactivated, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { useQuasar } from 'quasar'
import ConfirmDeleteDialog from 'src/shared/components/ConfirmDeleteDialog.vue'
import EntryCard from 'src/shared/components/lists/EntryCard.vue'
import EntryList from 'src/shared/components/lists/EntryList.vue'
import { useAsyncResource } from 'src/shared/composables/useAsyncResource'
import { settingsDateFormatter } from 'src/shared/composables/useMediaFormatters'
import { useListDelete } from 'src/shared/composables/useResourceList'
import CreateKeyDialog from './CreateKeyDialog.vue'
import { getConnections, disconnect, getMcpAccess, revokeMcpKey } from './integrationService'

const props = defineProps({
  userGuid: { type: String, default: null },
  mcpEnabled: { type: Boolean, default: true },
})
const { t, locale } = useI18n()
const q = useQuasar()
const formatDate = settingsDateFormatter({ locale, t })
const creating = ref(false)
const {
  data: access,
  loading,
  error,
  refresh,
} = useAsyncResource(
  async () => {
    if (props.userGuid) return getMcpAccess(props.userGuid)
    const [connections, mcp] = await Promise.all([
      getConnections(),
      props.mcpEnabled ? getMcpAccess(null) : { enabled: false, keys: [] },
    ])
    return { ...mcp, ...connections }
  },
  { immediate: true, watch: () => props.mcpEnabled },
)
const canCreate = computed(() => access.value && (!props.userGuid || access.value.enabled))
const { showDeleteDialog, itemToDelete, deleting, confirmDelete, performDelete } = useListDelete({
  deleteItem: (row) => (row.kind ? disconnect(row.guid) : revokeMcpKey(row.guid, props.userGuid)),
  errorContext: 'MCP',
  refresh,
  onError: () => q.notify({ type: 'negative', message: t('mcp.failed') }),
})

const sortFields = [
  { key: 'name', label: 'mcp.name' },
  { key: 'created_at', label: 'mcp.created' },
  { key: 'last_used_at', label: 'mcp.lastUsed' },
]
const rows = computed(() => {
  const keys = access.value?.keys ?? []
  const connections = access.value?.items ?? []
  return [...connections, ...keys].map((key) => {
    const scopes = key.scopes ?? ['catalog', ...(key.mcp_permissions ?? [])]
    const grants = scopes.map((scope) =>
      scope === 'catalog' ? t('mcp.catalog') : t('mcp.labels.' + scope),
    )
    const source = t('integrations.kind.' + (key.kind || 'mcpKey'))
    return {
      ...key,
      label: key.name,
      source,
      icon:
        key.kind === 'home_assistant'
          ? 'mdi-home-assistant'
          : key.kind === 'mcp'
            ? 'mdi-connection'
            : 'mdi-key-outline',
      action: key.kind && key.kind !== 'api' ? 'integrations.disconnect' : 'mcp.revoke',
      last_used_at: key.last_used_at ?? '',
      grants,
      searchTerms: [source, key.key_prefix, ...grants].join(' '),
    }
  })
})

onDeactivated(() => {
  creating.value = false
  showDeleteDialog.value = false
})
</script>

<style scoped lang="scss">
.key-usage {
  display: flex;
  flex-wrap: wrap;
  gap: 5px 16px;
  margin-top: 6px;
}
.grants {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  padding: 0 var(--inset) 14px;
  margin: 0;
  list-style: none;
  li {
    padding: 4px 9px;
    background: #ffffff0f;
    color: #d3d5da;
    border-radius: 7px;
    font-size: 12px;
    line-height: 1.4;
    overflow-wrap: anywhere;
  }
}
</style>
