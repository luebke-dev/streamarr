<template>
  <SettingsSections
    :sections="sections"
    :label="t('adminSettings.title')"
    v-slot="{ active, opened, current }"
  >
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
      <div v-if="opened.has('assistant')" v-show="active === 'assistant'">
        <AssistantSettings
          ref="assistant"
          :active="active === 'assistant'"
          @dirty="assistantDirty = $event"
        />
      </div>
      <BannersSettings v-if="active === 'banners'" />
      <div v-if="opened.has('backups')" v-show="active === 'backups'">
        <BackupRestoreCard :reload-settings="reloadSettings" />
      </div>
    </section>
  </SettingsSections>
</template>

<script setup>
import { supportsBilling } from 'src/platform/distribution'
import { usePageRefresh } from 'src/shared/composables/usePageRefresh'
import { computed, ref, reactive, onMounted, defineAsyncComponent } from 'vue'
import SettingsSections from './SettingsSections.vue'
import { useI18n } from 'vue-i18n'
import { useQuasar } from 'quasar'
import { useSettingsStore } from 'src/features/settings/settings'
import { useAuthStore } from 'src/shared/session/auth'
import { publicOrigin } from 'src/shared/utils/serverAddress'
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

const AssistantSettings = defineAsyncComponent(() => import('./AssistantSettings.vue'))
const assistant = ref(null)
const assistantDirty = ref(false)
const BannersSettings = defineAsyncComponent(() => import('../content/BannersSettings.vue'))
const settings = useSettingsStore()
const { t } = useI18n()
const $q = useQuasar()
const sections = computed(() =>
  [
    ['system', 'mdi-tune'],
    ['oidc', 'mdi-login-variant'],
    ['permissions', 'mdi-shield-lock-outline'],
    ['automation', 'mdi-autorenew'],
    ['assistant', 'mdi-robot-outline'],
    ['banners', 'mdi-bullhorn-outline'],
    ['backups', 'mdi-backup-restore'],
  ].map(([value, icon]) => ({
    value,
    icon,
    label: t('adminSettings.tabs.' + value),
    dirty: value === 'assistant' && assistantDirty.value,
  })),
)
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
  flag('registration', settings.fetchRegistrationSettings, async (enabled) => {
    await settings.updateRegistrationSettings(enabled)
    // The login screen can be reached after sign-out without reloading the app.
    useAuthStore().openRegistration = settings.registrationEnabled === true
  }),
  flag('invites', settings.fetchInviteSettings, settings.updateInviteSettings),
  flag('friends', settings.fetchFriendsSettings, settings.updateFriendsSettings),
  ...(supportsBilling
    ? [
        flag(
          'subscriptions',
          settings.fetchSubscriptionSettings,
          settings.updateSubscriptionSettings,
        ),
      ]
    : []),
]
async function loadFlag(item) {
  pending.add(item.name)
  try {
    await item.load()
  } catch {
    // The feature store exposes the failed state and retries on refresh.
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
    ...[systemForm, automation, acquisition, inactivity, oidc, permissions, assistant].map(
      (section) => section.value?.reload(),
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
