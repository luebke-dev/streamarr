<template>
  <q-card class="q-mt-md">
    <q-expansion-item
      icon="mdi-connection"
      :label="t('mcp.title')"
      @before-show="load"
      @hide="secret = ''"
    >
      <q-card-section>
        <p>{{ t('mcp.hint') }}</p>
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
            <router-link class="text-primary" to="/admin/setup?step=network">{{
              t('setupGuide.network')
            }}</router-link>
          </p>
          <q-list separator>
            <q-item v-for="item in access.keys" :key="item.guid" class="q-px-none">
              <q-item-section>
                <q-item-label>{{ item.name }}</q-item-label>
                <q-item-label caption>{{ item.key_prefix }}…</q-item-label>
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
          <q-form v-if="!secret" class="row items-center q-gutter-sm q-mt-sm" @submit="issue">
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
          </q-form>
          <div v-else class="q-mt-md">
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
import { ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { useQuasar } from 'quasar'
import { getMcpAccess, createMcpKey, revokeMcpKey } from 'src/services/accessAdminService'

const props = defineProps({ userGuid: { type: String, required: true } })
const { t } = useI18n()
const q = useQuasar()
const access = ref(null)
const busy = ref(false)
const failed = ref(false)
const name = ref('')
const secret = ref('')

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
    access.value = await getMcpAccess(props.userGuid)
  })
}

function issue() {
  if (!name.value || secret.value) return
  return attempt(async () => {
    const { key, ...item } = await createMcpKey(props.userGuid, name.value)
    access.value.keys.unshift(item)
    secret.value = key
    name.value = ''
  })
}

function revoke(item) {
  q.dialog({
    title: t('mcp.revoke'),
    message: t('mcp.confirm', { name: item.name }),
    cancel: true,
  }).onOk(() =>
    attempt(async () => {
      await revokeMcpKey(item.guid)
      if (secret.value.startsWith(item.key_prefix)) secret.value = ''
      access.value.keys = access.value.keys.filter((row) => row.guid !== item.guid)
    }),
  )
}
</script>
