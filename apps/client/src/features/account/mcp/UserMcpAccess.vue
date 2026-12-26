<template>
  <q-card flat :class="{ 'admin-card': userGuid }">
    <q-expansion-item
      icon="mdi-connection"
      :label="t('mcp.title')"
      :default-opened="!userGuid"
      @before-show="load"
      @hide="secret = ''"
    >
      <q-card-section>
        <p v-if="access?.enabled === false" role="status" class="text-warning">
          {{ t('mcp.blocked') }}
        </p>
        <p v-else>{{ t('mcp.hint') }}</p>
        <q-banner v-if="failed" role="alert" class="bg-negative text-white">
          {{ t('mcp.failed') }}
          <template #action
            ><q-btn flat no-caps :label="t('setupGuide.retry')" @click="load"
          /></template>
        </q-banner>
        <q-linear-progress v-if="busy" indeterminate />
        <template v-if="access">
          <q-input outlined readonly :model-value="access.endpoint" label="Streamable HTTP" />
          <p v-if="!access.endpoint.startsWith('https://')" class="text-warning q-mt-sm">
            {{ t('mcp.https') }}
            <router-link v-if="userGuid" class="text-primary" to="/admin/settings">{{
              t('setupGuide.network')
            }}</router-link>
          </p>
          <q-list separator>
            <q-item v-for="item in access.keys" :key="item.guid" class="q-px-none">
              <q-item-section>
                <q-item-label>{{ item.name }}</q-item-label>
                <q-item-label caption>{{ item.key_prefix }}…</q-item-label>
                <q-item-label caption>{{ permissionSummary(item) }}</q-item-label>
              </q-item-section>
              <q-item-section side>
                <q-btn
                  flat
                  no-caps
                  color="negative"
                  :disable="busy"
                  :label="t('mcp.revoke')"
                  @click="revoke(item)"
                />
              </q-item-section>
            </q-item>
          </q-list>
          <q-form v-if="access.enabled && !secret" class="q-mt-sm" @submit="issue">
            <q-list v-if="access.available_permissions?.length" class="q-mb-md" dense>
              <q-item-label header class="q-px-none">{{ t('mcp.grants') }}</q-item-label>
              <q-item
                v-for="grant in access.available_permissions"
                :key="grant"
                tag="label"
                class="q-px-none"
              >
                <q-item-section avatar>
                  <q-checkbox
                    v-model="permissions"
                    :val="grant"
                    :disable="busy"
                    :aria-label="t('mcp.permissions.' + grant)"
                  />
                </q-item-section>
                <q-item-section>{{ t('mcp.permissions.' + grant) }}</q-item-section>
              </q-item>
            </q-list>
            <div class="row items-center q-gutter-sm">
              <q-input
                class="col"
                outlined
                dense
                v-model.trim="name"
                maxlength="100"
                :label="t('mcp.name')"
              />
              <q-btn
                no-caps
                unelevated
                color="primary"
                type="submit"
                :disable="busy || !name"
                :label="t('mcp.create')"
              />
            </div>
          </q-form>
          <div v-else-if="secret" class="q-mt-md">
            <p role="status">{{ t('mcp.once') }}</p>
            <q-input
              :model-value="secret"
              readonly
              outlined
              autogrow
              type="textarea"
              label="Bearer token"
              @focus="(event) => event.target.select()"
            />
            <q-btn flat no-caps :label="t('mcp.dismiss')" @click="secret = ''" />
          </div>
        </template>
      </q-card-section>
    </q-expansion-item>
  </q-card>
</template>
<script setup>
import { ref, onDeactivated, onMounted } from 'vue'
import { useI18n } from 'vue-i18n'
import { useQuasar } from 'quasar'
import { getMcpAccess, createMcpKey, revokeMcpKey } from './mcpService'

const props = defineProps({ userGuid: { type: String, default: null } })
const { t } = useI18n()
const q = useQuasar()
const access = ref(null)
const busy = ref(false)
const failed = ref(false)
const name = ref('')
const permissions = ref([])

function permissionSummary(item) {
  return [
    t('mcp.catalog'),
    ...(item.mcp_permissions ?? []).map((p) => t('mcp.permissions.' + p)),
  ].join(' · ')
}

const secret = ref('')
onMounted(() => {
  if (!props.userGuid) void load()
})
onDeactivated(() => {
  secret.value = ''
})

async function attempt(action) {
  if (busy.value) return
  busy.value = true
  failed.value = false
  try {
    await action()
  } catch {
    failed.value = true
  } finally {
    busy.value = false
  }
}

function load() {
  return attempt(async () => {
    access.value = null
    secret.value = ''
    access.value = await getMcpAccess(props.userGuid)
  })
}

function issue() {
  if (!access.value?.enabled || !name.value || secret.value) return
  return attempt(async () => {
    const { key, ...item } = await createMcpKey(props.userGuid, name.value, [...permissions.value])
    access.value.keys.unshift(item)
    secret.value = key
    name.value = ''
    permissions.value = []
  })
}

function revoke(item) {
  q.dialog({
    title: t('mcp.revoke'),
    message: t('mcp.confirm', { name: item.name }),
    cancel: true,
  }).onOk(() =>
    attempt(async () => {
      await revokeMcpKey(item.guid, props.userGuid)
      if (secret.value.startsWith(item.key_prefix)) secret.value = ''
      access.value.keys = access.value.keys.filter((row) => row.guid !== item.guid)
    }),
  )
}
</script>
