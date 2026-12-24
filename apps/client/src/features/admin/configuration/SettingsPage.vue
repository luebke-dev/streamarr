<template>
  <q-page class="settings-page">
    <header>
      <q-tabs
        v-model="active"
        class="settings-tabs"
        inline-label
        no-caps
        align="left"
        active-color="white"
        indicator-color="primary"
        narrow-indicator
        :aria-label="t('adminSettings.title')"
      >
        <q-tab
          v-for="item in sections"
          :key="item.value"
          :name="item.value"
          :icon="item.icon"
          :label="item.label"
        />
      </q-tabs>
      <q-select
        v-model="active"
        dark
        outlined
        dense
        class="section-select"
        :options="sections"
        map-options
        emit-value
        behavior="menu"
        :aria-label="t('adminSettings.title')"
      >
        <template #prepend><q-icon :name="current.icon" size="21px" /></template>
      </q-select>
    </header>
    <section class="settings-panel" :aria-label="current.label">
      <div class="section-title">
        <h2>{{ t('adminSettings.' + active + '.title') }}</h2>
        <p>{{ t('adminSettings.' + active + '.description') }}</p>
      </div>
      <div v-show="active === 'system'">
        <SettingsForm
          ref="systemForm"
          :load="loadServer"
          :save="saveServer"
          :label="t('common.save')"
          v-slot="{ values, saving }"
        >
          <div class="fields">
            <q-input
              outlined
              dense
              v-model.trim="values.site_name"
              :label="t('adminSettings.system.siteName')"
              :hint="t('adminSettings.system.siteNameHint')"
              :disable="saving"
              :rules="[(name) => !!name || t('adminSettings.system.nameRequired')]"
            />
            <q-input
              outlined
              dense
              v-model.trim="values.app_url"
              :label="t('adminSettings.system.address')"
              placeholder="https://streamarr.example.org"
              :hint="t('adminSettings.system.addressHint')"
              :disable="saving"
              :rules="[(url) => !url || !!publicOrigin(url) || t('setupGuide.invalidUrl')]"
            />
          </div>
        </SettingsForm>
        <div class="feature-section">
          <h3>{{ t('adminSettings.features') }}</h3>
          <div class="switch-list">
            <div v-for="item in features" :key="item.name">
              <q-toggle
                v-if="!item.failed()"
                left-label
                dense
                :model-value="item.enabled()"
                :disable="pending.has(item.name)"
                @update:model-value="toggle(item, $event)"
                :aria-label="t('adminSettings.' + item.name + '.title')"
              >
                <span class="switch-copy">
                  <strong>{{ t('adminSettings.' + item.name + '.title') }}</strong>
                  <span>{{ t('adminSettings.' + item.name + '.description') }}</span>
                </span>
              </q-toggle>
              <div v-else class="feature-failure" role="alert">
                <span
                  >{{ t('adminSettings.' + item.name + '.title') }} ·
                  {{ t('adminSettings.errors.loadFailed') }}</span
                >
              </div>
            </div>
          </div>
        </div>
      </div>
      <div v-if="opened.has('oidc')" v-show="active === 'oidc'">
        <OidcSettingsCard ref="oidc" />
      </div>
      <div v-if="opened.has('permissions')" v-show="active === 'permissions'">
        <PermissionDefaultsCard ref="permissions" />
      </div>
      <div v-if="opened.has('automation')" v-show="active === 'automation'">
        <FavoritesAutomationCard ref="automation" />
        <AcquisitionPolicy ref="acquisition" />
        <div class="feature-section">
          <h3>{{ t('adminRuntimes.sessionAlerts') }}</h3>
          <SettingsForm
            ref="inactivity"
            :load="loadInactivity"
            :save="saveInactivity"
            :label="t('common.save')"
            v-slot="{ values, saving }"
          >
            <div class="switch-list">
              <q-toggle
                v-model="values.enabled"
                dense
                left-label
                :disable="saving"
                :aria-label="t('adminRuntimes.inactivity')"
              >
                <span class="switch-copy">
                  <strong>{{ t('adminRuntimes.inactivity') }}</strong>
                  <span>{{ t('adminRuntimes.inactivityHint') }}</span>
                </span>
              </q-toggle>
            </div>
            <div class="fields">
              <q-input
                v-model.number="values.minutes"
                dense
                outlined
                type="number"
                min="1"
                max="1440"
                step="1"
                :label="t('adminRuntimes.idleMinutes')"
                :disable="!values.enabled || saving"
                :rules="[(n) => validMinutes(n) || t('adminRuntimes.idleRange')]"
                hide-bottom-space
              />
            </div>
          </SettingsForm>
        </div>
      </div>
      <div v-if="opened.has('backups')" v-show="active === 'backups'">
        <BackupRestoreCard :reload-settings="reloadSettings" />
      </div>
    </section>
  </q-page>
</template>

<script setup>
import { usePageRefresh } from 'src/shared/composables/usePageRefresh'
import { computed, ref, reactive, onMounted, watch } from 'vue'
import { useRouter, useRoute } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { useQuasar } from 'quasar'
import { useSettingsStore } from 'src/features/settings/settings'
import { publicOrigin } from 'src/shared/utils/publicOrigin'
import {
  getFavoritesSettings,
  saveFavoritesSettings,
} from 'src/features/admin/system/systemAdminService'
import {
  getInactivitySettings,
  saveInactivitySettings,
} from 'src/features/admin/game-runtimes/gameRuntimesService'
import SettingsForm from 'src/features/admin/configuration/SettingsForm.vue'
import OidcSettingsCard from 'src/features/admin/configuration/OidcSettingsCard.vue'
import PermissionDefaultsCard from 'src/features/admin/configuration/PermissionDefaultsCard.vue'
import AcquisitionPolicy from 'src/features/admin/configuration/AcquisitionPolicy.vue'
import FavoritesAutomationCard from 'src/features/admin/configuration/FavoritesAutomationCard.vue'
import BackupRestoreCard from 'src/features/admin/configuration/BackupRestoreCard.vue'

const settings = useSettingsStore()
const route = useRoute(),
  router = useRouter()
const { t } = useI18n()
const $q = useQuasar()
const sections = computed(() =>
  [
    ['system', 'mdi-tune'],
    ['oidc', 'mdi-login-variant'],
    ['permissions', 'mdi-shield-lock-outline'],
    ['automation', 'mdi-autorenew'],
    ['backups', 'mdi-backup-restore'],
  ].map(([value, icon]) => ({ value, icon, label: t('adminSettings.tabs.' + value) })),
)
const current = computed(
  () => sections.value.find((s) => s.value === route.query.section) ?? sections.value[0],
)
const active = computed({
  get: () => current.value.value,
  set: (section) =>
    router.replace({
      path: route.path,
      query: { ...route.query, section: section === 'system' ? undefined : section },
    }),
})
// Keep unsaved fields when switching tabs, and defer private requests until first use.
const opened = reactive(new Set())
watch(active, (key) => opened.add(key), { immediate: true })
const systemForm = ref(null),
  automation = ref(null),
  acquisition = ref(null),
  inactivity = ref(null),
  oidc = ref(null),
  permissions = ref(null)
function serverValues() {
  return { site_name: settings.getSiteName, app_url: settings.publicUrl }
}
async function loadServer() {
  await settings.fetchSiteName()
  if (settings.siteNameError) throw settings.siteNameError
  return serverValues()
}
async function saveServer({ site_name, app_url }) {
  const changes = {}
  if (site_name !== settings.getSiteName) changes.site_name = site_name
  const origin = publicOrigin(app_url)
  if (origin !== settings.publicUrl) changes.app_url = origin
  if (Object.keys(changes).length) await settings.updateSystemSettings(changes)
  return serverValues()
}
const pending = reactive(new Set())
const favorites = ref(null)
function flag(name, load, save) {
  return {
    name,
    load,
    save,
    enabled: () => settings[name + 'Enabled'],
    failed: () => settings[name + 'Error'],
  }
}
const features = [
  flag('invites', settings.fetchInviteSettings, settings.updateInviteSettings),
  flag('friends', settings.fetchFriendsSettings, settings.updateFriendsSettings),
  flag('subscriptions', settings.fetchSubscriptionSettings, settings.updateSubscriptionSettings),
  {
    name: 'favorites',
    enabled: () => !!favorites.value?.favorites_permanent,
    failed: () => !favorites.value && !pending.has('favorites'),
    load: async () => {
      favorites.value = await getFavoritesSettings()
    },
    save: async (enabled) => {
      favorites.value = await saveFavoritesSettings({ favorites_permanent: enabled })
    },
  },
]
async function loadFlag(item) {
  pending.add(item.name)
  try {
    await item.load()
  } catch {
    if (item.name === 'favorites') favorites.value = null
  } finally {
    pending.delete(item.name)
  }
}
async function toggle(item, value) {
  if (pending.has(item.name)) return
  pending.add(item.name)
  try {
    await item.save(value)
  } catch {
    $q.notify({ type: 'negative', message: t('adminSettings.errors.saveFailed') })
  } finally {
    pending.delete(item.name)
  }
}
const validMinutes = (n) => Number.isInteger(n) && n >= 1 && n <= 1440
let savedMinutes
async function loadInactivity() {
  const values = await getInactivitySettings()
  savedMinutes = values.minutes
  return values
}
async function saveInactivity({ enabled, minutes }) {
  // Disabling alerts with an unfinished input must retain the saved interval.
  const values = await saveInactivitySettings({
    enabled,
    minutes: !enabled && !validMinutes(minutes) ? savedMinutes : minutes,
  })
  savedMinutes = values.minutes
  return values
}
function reloadSettings() {
  return Promise.all([
    ...features.map(loadFlag),
    ...[systemForm, automation, acquisition, inactivity, oidc, permissions].map((section) =>
      section.value?.reload(),
    ),
  ])
}
onMounted(() => Promise.all(features.map(loadFlag)))
usePageRefresh(
  () =>
    Promise.all(features.filter((item) => item.failed() && !pending.has(item.name)).map(loadFlag)),
  15000,
)
</script>
<style lang="scss">
.settings-page {
  width: min(1120px, 100%);
  margin-inline: auto;
  padding: clamp(16px, 3vw, 36px);
  color: #f7f8fb;
  container: system-settings / inline-size;
  --settings-border: #ffffff19;
  --settings-muted: #a7acb6;
  h1,
  h2,
  h3 {
    margin: 0;
    font-weight: 600;
    line-height: 1.24;
    letter-spacing: -0.02em;
  }
  h1 {
    font-size: clamp(23px, 3vw, 32px);
    margin-bottom: 22px;
  }
  h2 {
    font-size: 21px;
  }
  h3 {
    font-size: 16px;
    margin-bottom: 14px;
  }
  .section-select {
    display: none;
  }
  .settings-tabs {
    border-bottom: 1px solid var(--settings-border);
    color: #bbc0cc;
    .q-tab {
      padding-inline: 14px;
      min-height: 48px;
    }
    .q-tab__icon {
      font-size: 19px;
    }
    .q-tab__label {
      font-weight: 500;
      letter-spacing: normal;
    }
  }
  .settings-panel {
    margin-top: 24px;
    background: #101115;
    border: 1px solid var(--settings-border);
    border-radius: 16px;
    padding: clamp(16px, 3vw, 28px);
    min-width: 0;
  }
  .section-title {
    margin-bottom: 24px;
  }
  .section-title p,
  .form-note {
    font-weight: 400;
    font-size: 14px;
    color: var(--settings-muted);
    line-height: 1.55;
    margin: 6px 0 0;
  }
  .settings-form,
  .fields,
  .backup-layout {
    display: grid;
    grid-template-columns: minmax(0, 1fr);
    gap: 22px;
    align-items: start;
  }
  .fields {
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 18px;
  }
  .fields.three {
    grid-template-columns: repeat(3, minmax(0, 1fr));
  }
  .fields .full {
    grid-column: 1 / -1;
  }
  .q-field {
    min-width: 0;
  }
  .q-field__bottom {
    font-size: 12px;
    line-height: 1.45;
    padding: 5px 0 0;
    min-height: 0;
  }
  .q-field:not(.q-field--error) .q-field__bottom {
    color: var(--settings-muted);
  }
  .q-field--outlined .q-field__control {
    border-radius: 9px;
    background: #08090b;
    &::before {
      border-color: #ffffff30;
    }
  }
  .q-field--outlined.q-field--focused .q-field__control::before {
    border-color: currentColor;
  }
  .q-field__label {
    color: #c0c5d0;
  }
  .q-field--dense .q-field__control,
  .q-field--dense .q-field__marginal {
    min-height: 48px;
    height: auto;
  }
  .q-field--dense.q-field--labeled:not(.q-field--auto-height) .q-field__native {
    min-height: 48px;
    padding-top: 19px;
  }
  .q-field--dense.q-field--labeled.q-field--auto-height .q-field__control-container {
    padding-top: 17px;
    .q-field__native {
      min-height: 31px;
      padding-top: 0;
    }
  }
  .q-field--dense .q-field__label {
    top: 14px;
  }
  .q-field--dense.q-field--float .q-field__label {
    transform: translateY(-46%) scale(0.75);
  }
  .form-actions {
    display: flex;
    justify-content: flex-end;
    gap: 12px;
    flex-wrap: wrap;
  }
  .form-actions .q-btn,
  .backup-layout .q-btn {
    min-height: 42px;
    border-radius: 10px;
    font-weight: 600;
    letter-spacing: 0;
  }
  .feature-section {
    margin-top: 24px;
    padding-top: 24px;
    border-top: 1px solid var(--settings-border);
  }
  .feature-section h3 {
    margin-bottom: 5px;
  }
  .switch-list {
    display: grid;
    grid-template-columns: minmax(0, 1fr);
  }
  .switch-list > * + * {
    border-top: 1px solid var(--settings-border);
  }
  .switch-list .q-toggle,
  .feature-failure {
    display: flex;
    width: 100%;
    justify-content: space-between;
    align-items: center;
    gap: 16px;
    padding: 15px 0;
    min-height: 52px;
  }
  .switch-list .q-toggle__label {
    padding: 0;
    line-height: 1.45;
    overflow-wrap: anywhere;
  }
  .switch-copy {
    display: grid;
    gap: 4px;
  }
  .switch-copy strong {
    font-size: 15px;
    font-weight: 550;
  }
  .switch-copy span {
    font-size: 13px;
    color: var(--settings-muted);
  }
  .feature-failure {
    color: var(--q-warning);
  }
  .backup-layout .q-banner {
    overflow-wrap: anywhere;
  }
  .backup-layout .q-item__label {
    overflow-wrap: anywhere;
  }
  @container system-settings (max-width: 860px) {
    .fields.three {
      grid-template-columns: minmax(0, 1fr);
    }
    .settings-tabs .q-tab__icon {
      display: none;
    }
  }
  @container system-settings (max-width: 690px) {
    .settings-tabs {
      display: none;
    }
    .section-select {
      display: flex;
    }
    .fields {
      grid-template-columns: minmax(0, 1fr);
      gap: 16px;
    }
    .settings-panel {
      margin-top: 16px;
    }
    .form-actions .q-btn {
      flex: 1;
    }
    .section-title {
      margin-bottom: 19px;
    }
    .section-title p {
      font-size: 13px;
    }
  }
}
</style>
