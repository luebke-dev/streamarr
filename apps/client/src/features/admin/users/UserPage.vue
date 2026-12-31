<template>
  <q-page class="admin-config admin-access">
    <q-banner v-if="error" class="text-warning" role="alert">{{
      t('adminUserPage.' + errorKey)
    }}</q-banner>
    <q-skeleton v-else-if="!user || user.guid !== guid" height="140px" />
    <div v-else :key="guid" class="access-stack">
      <UserHeaderCard :user="user" @edit="$router.push('/admin/users/' + guid + '/edit')" />
      <q-tabs
        v-model="tab"
        class="access-tabs"
        align="justify"
        no-caps
        indicator-color="primary"
        active-color="white"
        dense
      >
        <q-tab v-for="name in tabs" :key="name" :name="name" :label="t('adminUserPage.' + name)" />
      </q-tabs>
      <q-tab-panels v-model="tab" keep-alive class="bg-transparent">
        <q-tab-panel name="overview" class="q-pa-none">
          <div class="access-stack">
            <AdminPanel
              v-for="section in sections"
              :key="section.title"
              :title="t('adminUserPage.' + section.title)"
              :icon="section.icon"
            >
              <dl class="access-body details">
                <div v-for="field in section.fields" :key="field.key">
                  <dt>{{ t('adminUserPage.' + field.key) }}</dt>
                  <dd>
                    <span>{{ field.value }}</span>
                    <q-btn
                      v-if="field.key === 'userId'"
                      flat
                      round
                      size="sm"
                      icon="mdi-content-copy"
                      :aria-label="t('adminUserPage.copyId')"
                      @click="copyId"
                    >
                      <q-tooltip>{{ t('adminUserPage.copyId') }}</q-tooltip>
                    </q-btn>
                  </dd>
                </div>
              </dl>
            </AdminPanel>
            <q-expansion-item
              :label="t('stores.shared')"
              icon="mdi-gamepad-variant-outline"
              v-model="showStores"
            >
              <StoreLibraries v-if="showStores" :key="guid" :owner="guid" class="q-px-md" />
            </q-expansion-item>
          </div>
        </q-tab-panel>
        <q-tab-panel name="access" class="q-pa-none">
          <UserAccessSection :user="user" />
        </q-tab-panel>
        <q-tab-panel name="activity" class="q-pa-none">
          <UserActivity :user-guid="guid" />
        </q-tab-panel>
        <q-tab-panel name="devices" class="q-pa-none">
          <UserDevicesSection :user-guid="guid" />
        </q-tab-panel>
      </q-tab-panels>
    </div>
  </q-page>
</template>
<script setup>
import { computed, defineAsyncComponent, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { useClipboard } from 'src/shared/composables/useClipboard'
import { UI_LANGUAGES } from 'src/shared/utils/mediaLanguages'
import { useAsyncResource } from 'src/shared/composables/useAsyncResource'
import { usePageRefresh } from 'src/shared/composables/usePageRefresh'
import { getUser } from 'src/features/admin/access/accessAdminService'
import { formatDate } from 'src/shared/composables/useMediaFormatters'
import AdminPanel from 'src/features/admin/common/AdminPanel.vue'
import UserAccessSection from './UserAccessSection.vue'
import UserDevicesSection from 'src/features/admin/users/UserDevicesSection.vue'
import UserActivity from 'src/features/admin/users/UserActivity.vue'
import UserHeaderCard from 'src/features/admin/users/UserHeaderCard.vue'

const route = useRoute()
const guid = computed(() => route.params.guid)
const { t, locale } = useI18n()
const showStores = ref(false)
const StoreLibraries = defineAsyncComponent(
  () => import('src/features/gaming/launchers/StoreLibraries.vue'),
)
const tabs = ['overview', 'access', 'activity', 'devices']
const tab = ref(tabs[0])
watch(guid, () => {
  showStores.value = false
  tab.value = tabs[0]
})
const {
  data: user,
  loading,
  error,
  refresh,
} = useAsyncResource(() => getUser(guid.value), { immediate: true, watch: guid })
const errorKey = computed(
  () =>
    ({ 404: 'errorNotFound', 403: 'errorForbidden' })[error.value?.response?.status] || 'errorLoad',
)
usePageRefresh(refresh, 15000, {
  enabled: () => !!error.value && errorKey.value === 'errorLoad' && !loading.value,
})
const date = (value) =>
  formatDate(value, { locale: locale.value, fallback: t('adminUserPage.unknown') })
function section(title, icon, values) {
  const fields = Object.entries(values)
    .filter(([, value]) => !!value)
    .map(([key, value]) => ({ key, value }))
  return { title, icon, fields }
}
const sections = computed(() => {
  const a = user.value
  if (!a) return []
  return [
    section('accountInfo', 'mdi-account-outline', {
      username: a.preferred_username,
      groups: a.groups,
      locale: a.locale,
      createdAt: date(a.created_at),
      updatedAt: date(a.updated_at),
      userId: a.guid,
    }),
    section('authentication', 'mdi-shield-lock-outline', {
      authMethod: a.oidc_provider
        ? 'OIDC · ' + a.oidc_provider
        : t('adminUserPage.authMethodLocal'),
      lastLogin: a.last_login ? date(a.last_login) : t('adminUserPage.never'),
      oidcSubject: a.oidc_sub,
    }),
    section('languagePreferences', 'mdi-translate', {
      uiLanguage:
        UI_LANGUAGES.find((option) => option.value === a.ui_language)?.label ||
        t('adminUserPage.default'),
      audioLanguages:
        a.audio_languages?.join(', ') || a.audio_language || t('adminUserPage.default'),
      subtitleLanguage: a.subtitle_language || t('adminUserPage.disabled'),
    }),
  ]
})
const { copy } = useClipboard()
const copyId = () =>
  copy(guid.value, {
    successMessage: t('adminUserPage.copied'),
    errorMessage: t('adminUserPage.copyFailed'),
  })
</script>
<style scoped lang="scss">
.details {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 242px), 1fr));
  gap: 16px;
  margin: 0;
  dt {
    color: #b6bbc3;
    font-size: 12px;
  }
  dd {
    display: flex;
    align-items: center;
    margin: 3px 0 0;
    gap: 6px;
    min-height: 23px;
  }
  @container panel (max-width:530px) {
    gap: 12px;
    > div {
      display: flex;
      justify-content: space-between;
      align-items: center;
      gap: 10px;
    }
    dt {
      flex-basis: 37%;
    }
    dd {
      margin: 0;
      text-align: right;
      justify-content: flex-end;
      min-width: 0;
      max-width: 62%;
    }
  }
}
</style>
