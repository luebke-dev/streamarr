<template>
  <q-page class="admin-config admin-access">
    <q-banner v-if="error" class="text-warning" role="alert">{{
      t('editUser.loadError')
    }}</q-banner>
    <q-skeleton v-else-if="loading || !record || record.guid !== guid" height="140px" />
    <UserBasicInfoForm
      v-else-if="!guid"
      v-model="record"
      :loading="saving"
      create
      @submit="saveAccount"
      @cancel="goBack"
    />
    <div v-else :key="guid" class="access-stack">
      <UserHeaderCard :user="record.saved" :editable="false" />
      <q-tabs
        v-model="tab"
        class="access-tabs"
        align="justify"
        no-caps
        indicator-color="primary"
        active-color="white"
        dense
      >
        <q-tab name="account" :label="t('editUser.accountTab')" />
        <q-tab name="playback" :label="t('editUser.playTab')" />
      </q-tabs>
      <q-tab-panels v-model="tab" keep-alive class="bg-transparent">
        <q-tab-panel name="account" class="q-pa-none">
          <UserBasicInfoForm
            v-model="record"
            :loading="saving"
            @submit="saveAccount"
            @cancel="goBack"
          />
        </q-tab-panel>
        <q-tab-panel name="playback" class="q-pa-none">
          <UserPlaybackPreferencesForm :user-guid="guid" />
        </q-tab-panel>
      </q-tab-panels>
    </div>
  </q-page>
</template>
<script setup>
import { computed, ref, watch } from 'vue'
import { useRouter, useRoute } from 'vue-router'
import { useQuasar } from 'quasar'
import { useI18n } from 'vue-i18n'
import { useAsyncResource } from 'src/shared/composables/useAsyncResource'
import { usePageRefresh } from 'src/shared/composables/usePageRefresh'
import { AVAILABLE_LOCALES } from 'src/i18n'
import { getUser, createUser } from 'src/features/admin/access/accessAdminService'
import { updateUser, updateUserPassword } from 'src/shared/session/userApi'
import UserHeaderCard from 'src/features/admin/users/UserHeaderCard.vue'
import UserBasicInfoForm from 'src/features/admin/users/UserBasicInfoForm.vue'
import UserPlaybackPreferencesForm from 'src/features/admin/users/UserPlaybackPreferencesForm.vue'

const router = useRouter()
const route = useRoute()
const q = useQuasar()
const { t } = useI18n()
const guid = computed(() => route.params.guid)
const tab = ref('account')
const saving = ref(false)
watch(guid, () => {
  tab.value = 'account'
})

const {
  data: record,
  loading,
  error,
  refresh,
} = useAsyncResource(
  async () => {
    const id = guid.value
    if (!id)
      return {
        first_name: '',
        last_name: '',
        email: '',
        password: '',
        is_active: true,
        is_superuser: false,
      }
    const saved = await getUser(id)
    if (saved.guid !== id) throw new Error('Unexpected account')
    return {
      ...saved,
      saved,
      password: '',
      ui_language: AVAILABLE_LOCALES.includes(saved.ui_language) ? saved.ui_language : null,
      audio_languages: saved.audio_languages ?? [saved.audio_language || 'en'],
    }
  },
  { immediate: true, watch: guid },
)
usePageRefresh(refresh, 15000, { enabled: () => !!error.value && !loading.value })

function goBack() {
  return router.push('/admin/users')
}
async function saveAccount() {
  const current = record.value
  if (!current || current.guid !== guid.value || saving.value || loading.value || error.value)
    return
  const {
    guid: id,
    first_name,
    last_name,
    email,
    is_active,
    is_superuser,
    ui_language,
    audio_languages,
    subtitle_language,
    password,
  } = current
  const account = { first_name, last_name, email, is_active, is_superuser }
  let saved = false
  saving.value = true
  try {
    if (!id) {
      await createUser(password?.trim() ? { ...account, password } : account)
    } else {
      if (ui_language) account.ui_language = ui_language
      await updateUser(id, { ...account, audio_languages, subtitle_language })
      saved = true
      current.saved = { ...current.saved, ...account }
      if (password?.trim()) await updateUserPassword(id, { new_password: password })
    }
    if (record.value !== current || guid.value !== id) return
    q.notify({ type: 'positive', message: t('common.saved') })
    await goBack()
  } catch {
    const key = saved ? 'partialSave' : id ? 'saveError' : 'createError'
    if (guid.value === id) q.notify({ type: 'negative', message: t('editUser.' + key) })
  } finally {
    saving.value = false
  }
}
</script>
