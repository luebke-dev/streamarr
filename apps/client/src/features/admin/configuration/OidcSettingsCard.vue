<template>
  <SettingsForm
    ref="form"
    :load="load"
    :save="save"
    :label="t('adminSettings.oidc.save')"
    v-slot="{ values, saving }"
  >
    <div class="switch-list">
      <q-toggle
        v-for="[key, label] in switches"
        :key="key"
        left-label
        dense
        v-model="values[key]"
        :label="t('adminSettings.oidc.' + label)"
        :disable="saving"
      />
    </div>
    <div class="fields">
      <q-input
        outlined
        dense
        v-model.trim="values.client_id"
        label="Client ID"
        :disable="saving"
        autocomplete="off"
      />
      <q-input
        outlined
        dense
        v-model="values.client_secret"
        label="Client Secret"
        type="password"
        autocomplete="new-password"
        :disable="saving"
        :hint="values.client_secret_configured ? t('adminSettings.oidc.keepSecret') : undefined"
        hide-bottom-space
      />
      <q-input
        class="full"
        outlined
        dense
        v-model.trim="values.server_metadata_url"
        label="Discovery URL"
        placeholder="https://idp.example.org/.well-known/openid-configuration"
        :disable="saving"
      />
      <q-input
        outlined
        dense
        v-model.trim="values.redirect_uri"
        label="Redirect URI"
        :disable="saving"
      />
      <q-input
        outlined
        dense
        v-model.trim="values.post_logout_redirect_uri"
        label="Post Logout Redirect URI"
        :disable="saving"
      />
      <q-input
        class="full"
        outlined
        dense
        v-model="values.scopeText"
        label="Scopes"
        :hint="t('adminSettings.oidc.scopesHint')"
        :disable="saving"
      />
    </div>
  </SettingsForm>
</template>

<script setup>
import { ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { getOidcSettings, saveOidcSettings } from 'src/features/admin/system/systemAdminService'
import SettingsForm from './SettingsForm.vue'

const { t } = useI18n()
const form = ref(null)
const switches = [
  ['enabled', 'enable'],
  ['local_auth_enabled', 'allowLocalLogin'],
  ['auto_register_users', 'autoRegisterUsers'],
]
function edit(data) {
  return { ...data, client_secret: '', scopeText: (data.scopes || []).join(' ') }
}
async function load() {
  return edit(await getOidcSettings())
}
async function save(values) {
  const { client_id, client_secret, server_metadata_url, redirect_uri, post_logout_redirect_uri } =
    values
  const payload = {
    ...Object.fromEntries(switches.map(([key]) => [key, values[key]])),
    client_id,
    server_metadata_url,
    redirect_uri,
    post_logout_redirect_uri,
    scopes: values.scopeText.split(/\s+/).filter(Boolean),
    ...(client_secret ? { client_secret } : {}),
  }
  return edit(await saveOidcSettings(payload))
}
defineExpose({ reload: () => form.value?.reload() })
</script>
