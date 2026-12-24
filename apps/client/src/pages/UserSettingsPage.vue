<template>
  <q-page class="account-page">
    <div class="account-layout" :class="{ 'has-selection': selected }">
      <aside class="account-menu">
        <div class="identity">
          <UserAvatar :user="account" size="48px" />
          <div class="identity-copy">
            <strong class="ellipsis" :title="displayName">{{ displayName }}</strong>
            <span class="ellipsis" :title="account.email">{{ account.email }}</span>
          </div>
          <ApproveDevice
            v-if="authStore.qrLoginEnabled"
            @approved="devicesSection?.scheduleReload()"
          />
        </div>
        <nav :aria-label="t('settings.title')">
          <div v-for="group in groups" :key="group.label" class="nav-group">
            <h2>{{ t('settings.' + group.label) }}</h2>
            <router-link
              v-for="item in group.items"
              :key="item.key"
              :to="item.to ?? { path: route.path, query: { ...route.query, section: item.key } }"
              :class="{ chosen: active === item.key }"
              :aria-current="active === item.key ? 'page' : null"
            >
              <q-icon :name="item.icon" size="21px" />
              <span>{{ t(item.label ?? 'settings.' + item.key) }}</span>
              <q-icon name="mdi-chevron-right" size="18px" />
            </router-link>
          </div>
        </nav>
        <q-btn
          no-caps
          flat
          class="account-signout full-width"
          icon="mdi-logout"
          :label="t('userMenu.logout')"
          @click="confirmLogout"
        />
      </aside>

      <section class="account-content" :aria-label="t('settings.' + active)">
        <router-link
          class="return-link"
          :to="{ path: route.path, query: { ...route.query, section: undefined } }"
          replace
        >
          <q-icon name="mdi-chevron-left" size="22px" />{{ t('settings.title') }}
        </router-link>
        <SettingsHeading v-if="sectionHints[active]" :description="t(sectionHints[active])" />
        <q-linear-progress v-if="fetchingProfile && needsAccount" indeterminate />
        <q-banner
          v-else-if="profileError && needsAccount"
          class="rounded-borders bg-dark"
          role="alert"
        >
          {{ t('settings.loadUserInfoError') }}
          <template #action>
            <q-btn
              flat
              no-caps
              icon="mdi-refresh"
              :label="t('common.refresh')"
              @click="loadUserInfo"
            />
          </template>
        </q-banner>
        <template v-else>
          <template v-if="active === 'profile'">
            <q-card flat bordered>
              <q-card-section>
                <h2 class="text-h6 q-mt-none q-mb-lg">{{ t('settings.personalInfo') }}</h2>
                <q-form @submit="updateProfile" class="profile-form">
                  <AvatarField
                    v-model="photoChange"
                    :user="account"
                    :disabled="updating"
                    @reading="readingPhoto = $event"
                  />
                  <div class="row q-col-gutter-md">
                    <div class="col-12 col-sm-6">
                      <q-input
                        v-model="profileForm.first_name"
                        :label="$t('settings.firstName')"
                        outlined
                        hide-bottom-space
                        dense
                        :loading="updating"
                        :disable="updating"
                        :rules="[(val) => !!val || $t('settings.firstNameRequired')]"
                      />
                    </div>

                    <div class="col-12 col-sm-6">
                      <q-input
                        v-model="profileForm.last_name"
                        :label="$t('settings.lastName')"
                        outlined
                        hide-bottom-space
                        dense
                        :loading="updating"
                        :disable="updating"
                        :rules="[(val) => !!val || $t('settings.lastNameRequired')]"
                      />
                    </div>
                  </div>

                  <q-input
                    v-model="profileForm.email"
                    :label="$t('settings.email')"
                    type="email"
                    outlined
                    hide-bottom-space
                    dense
                    :loading="updating"
                    :disable="updating || isOIDCUser"
                    :rules="[(val) => !!val || $t('settings.emailRequired')]"
                    :hint="isOIDCUser ? $t('settings.emailReadonly') : undefined"
                  />

                  <q-input
                    v-model="profileForm.preferred_username"
                    :label="$t('settings.username')"
                    outlined
                    hide-bottom-space
                    dense
                    :loading="updating"
                    :disable="updating"
                    :hint="$t('settings.usernameHint')"
                  />

                  <div class="profile-actions">
                    <q-btn
                      type="submit"
                      color="primary"
                      :label="$t('settings.updateProfile')"
                      :loading="updating"
                      :disable="updating || readingPhoto || !hasProfileChanges"
                      no-caps
                      unelevated
                    />
                    <q-btn
                      flat
                      no-caps
                      :label="$t('common.reset')"
                      color="grey-4"
                      @click="resetProfileForm"
                      :disable="updating || readingPhoto || !hasProfileChanges"
                    />
                  </div>
                </q-form>
              </q-card-section>
            </q-card>
            <q-card flat bordered class="q-mt-md">
              <q-card-section>
                <h2 class="text-h6 q-mt-none q-mb-md">{{ t('settings.accountInfo') }}</h2>
                <dl class="facts">
                  <div>
                    <dt>{{ t('settings.accountStatus') }}</dt>
                    <dd>
                      <span class="status-point" :class="{ online: userInfo.is_active }" />
                      {{ t(userInfo.is_active ? 'settings.active' : 'settings.inactive') }}
                      <template v-if="userInfo.is_superuser">
                        · {{ t('settings.administrator') }}</template
                      >
                    </dd>
                  </div>
                  <div v-if="isOIDCUser">
                    <dt>{{ t('settings.authentication') }}</dt>
                    <dd>{{ t('settings.oidcProvider') }}</dd>
                  </div>
                  <div>
                    <dt>{{ t('settings.registeredSince') }}</dt>
                    <dd>{{ formatDate(userInfo.created_at) }}</dd>
                  </div>
                  <div>
                    <dt>{{ t('settings.userId') }}</dt>
                    <dd class="user-id">{{ userInfo.guid || '–' }}</dd>
                  </div>
                </dl>
              </q-card-section>
            </q-card>
          </template>
          <template v-if="active === 'language'">
            <div class="q-mb-lg">
              <q-card flat bordered>
                <q-card-section>
                  <div class="q-gutter-md">
                    <!-- UI Language -->
                    <div>
                      <div class="text-subtitle2 q-mb-sm">
                        <q-icon name="mdi-web" class="q-mr-xs" />
                        {{ $t('settings.uiLanguage') }}
                      </div>
                      <q-select
                        v-model="selectedUiLanguage"
                        :options="availableUiLanguages"
                        option-value="value"
                        option-label="label"
                        emit-value
                        map-options
                        outlined
                        dense
                        :loading="updatingLanguages"
                        @update:model-value="updateLanguageSettings"
                      >
                        <template v-slot:prepend>
                          <q-icon name="mdi-web" />
                        </template>
                        <template v-slot:selected-item="scope">
                          <div class="row items-center q-gutter-sm">
                            <span class="text-h6">{{ scope.opt.flag }}</span>
                            <span>{{ scope.opt.label }}</span>
                          </div>
                        </template>
                        <template v-slot:option="scope">
                          <q-item v-bind="scope.itemProps">
                            <q-item-section avatar>
                              <span class="text-h6">{{ scope.opt.flag }}</span>
                            </q-item-section>
                            <q-item-section>
                              <q-item-label>{{ scope.opt.label }}</q-item-label>
                            </q-item-section>
                          </q-item>
                        </template>
                      </q-select>
                    </div>

                    <!-- Audio Languages -->
                    <div>
                      <div class="text-subtitle2 q-mb-sm">
                        <q-icon name="mdi-volume-high" class="q-mr-xs" />
                        {{ $t('settings.audioLanguages') }}
                      </div>
                      <LanguagePrioritySelector
                        v-model="selectedAudioLanguages"
                        :options="availableMediaLanguages"
                        :hint="$t('settings.audioLanguagesHint')"
                        :loading="updatingLanguages"
                        prepend-icon="mdi-volume-high"
                        @change="updateLanguageSettings"
                      />
                    </div>

                    <!-- Subtitle Language -->
                    <div>
                      <div class="text-subtitle2 q-mb-sm">
                        <q-icon name="mdi-closed-caption" class="q-mr-xs" />
                        {{ $t('settings.subtitleLanguage') }}
                      </div>
                      <q-select
                        v-model="selectedSubtitleLanguage"
                        :options="availableSubtitleLanguages"
                        option-value="value"
                        option-label="label"
                        emit-value
                        map-options
                        outlined
                        dense
                        clearable
                        :loading="updatingLanguages"
                        @update:model-value="updateLanguageSettings"
                      >
                        <template v-slot:prepend>
                          <q-icon name="mdi-closed-caption" />
                        </template>
                        <template v-slot:selected-item="scope">
                          <div class="row items-center q-gutter-sm">
                            <span class="text-h6">{{ scope.opt.flag }}</span>
                            <span>{{ scope.opt.label }}</span>
                          </div>
                        </template>
                        <template v-slot:option="scope">
                          <q-item v-bind="scope.itemProps">
                            <q-item-section avatar>
                              <span class="text-h6">{{ scope.opt.flag }}</span>
                            </q-item-section>
                            <q-item-section>
                              <q-item-label>{{ scope.opt.label }}</q-item-label>
                            </q-item-section>
                          </q-item>
                        </template>
                      </q-select>
                      <div class="text-caption text-grey-6 q-mt-xs q-ml-sm">
                        {{ $t('settings.subtitleHint') }}
                      </div>
                    </div>
                  </div>
                </q-card-section>
              </q-card>
            </div>
          </template>
          <template v-if="active === 'security'">
            <div class="q-mb-lg">
              <q-card flat bordered class="q-mb-md">
                <q-card-section>
                  <div class="text-h6 q-mb-md">
                    <q-icon name="mdi-lock" class="q-mr-sm" />
                    {{ $t('settings.changePassword') }}
                  </div>

                  <div class="text-body2 text-grey-6 q-mb-md">
                    {{ $t('settings.changePasswordDescription') }}
                  </div>

                  <FormBanner
                    v-if="isOIDCUser"
                    type="info"
                    :message="$t('settings.oidcPasswordInfo')"
                    no-margin
                    class="q-mb-md"
                  />

                  <q-form v-else @submit="changePassword" class="q-gutter-md">
                    <q-input
                      v-model="passwordForm.currentPassword"
                      :type="showCurrentPassword ? 'text' : 'password'"
                      :label="$t('settings.currentPassword')"
                      outlined
                      :rules="[(val) => !!val || $t('settings.currentPasswordRequired')]"
                    >
                      <template v-slot:append>
                        <q-icon
                          :name="showCurrentPassword ? 'mdi-eye-off' : 'mdi-eye'"
                          class="cursor-pointer"
                          @click="showCurrentPassword = !showCurrentPassword"
                        />
                      </template>
                    </q-input>

                    <q-input
                      v-model="passwordForm.newPassword"
                      :type="showNewPassword ? 'text' : 'password'"
                      :label="$t('settings.newPassword')"
                      outlined
                      :rules="[
                        (val) => !!val || $t('settings.newPasswordRequired'),
                        (val) => val.length >= 8 || $t('settings.passwordMinLength'),
                      ]"
                    >
                      <template v-slot:append>
                        <q-icon
                          :name="showNewPassword ? 'mdi-eye-off' : 'mdi-eye'"
                          class="cursor-pointer"
                          @click="showNewPassword = !showNewPassword"
                        />
                      </template>
                    </q-input>

                    <q-input
                      v-model="passwordForm.confirmPassword"
                      :type="showNewPassword ? 'text' : 'password'"
                      :label="$t('settings.confirmPassword')"
                      outlined
                      :rules="[
                        (val) => !!val || $t('settings.confirmPasswordRequired'),
                        (val) =>
                          val === passwordForm.newPassword || $t('settings.passwordMismatch'),
                      ]"
                    />

                    <q-btn
                      no-caps
                      type="submit"
                      color="primary"
                      icon="mdi-lock-reset"
                      :label="$t('settings.changePasswordBtn')"
                      :loading="changingPassword"
                    />
                  </q-form>
                </q-card-section>
              </q-card>

              <!-- Danger Zone -->
              <q-card flat bordered class="border-negative">
                <q-card-section class="text-negative q-pb-none">
                  <div class="text-h6">
                    <q-icon name="mdi-delete-outline" class="q-mr-sm" />
                    {{ $t('settings.deleteAccount') }}
                  </div>
                </q-card-section>
                <q-card-section>
                  <div class="text-body2 text-grey-7 q-mb-md">
                    {{ $t('settings.dangerZoneDescription') }}
                  </div>
                  <q-btn
                    no-caps
                    outline
                    color="negative"
                    icon="mdi-delete-forever"
                    :label="$t('settings.deleteAccount')"
                    @click="confirmDeleteAccount"
                  />
                </q-card-section>
              </q-card>
            </div>
          </template>
          <template v-if="active === 'connection'">
            <div class="q-mb-lg">
              <q-card flat bordered>
                <q-card-section>
                  <div class="text-h6 q-mb-md">
                    <q-icon name="mdi-server-network" class="q-mr-sm" />
                    {{ $t('settings.serverConnection') }}
                  </div>
                  <p class="text-body2 text-grey-6 q-mb-md">
                    {{ $t('settings.serverConnectionHint') }}
                  </p>
                  <q-input
                    v-model="desktopServerUrl"
                    :label="$t('settings.serverUrl')"
                    outlined
                    placeholder="https://streamarr.example.com"
                    :rules="[(value) => isServerAddress(value) || $t('auth.serverAddressInvalid')]"
                    class="q-mb-md"
                  >
                    <template v-slot:prepend>
                      <q-icon name="mdi-web" />
                    </template>
                  </q-input>
                  <q-btn
                    color="primary"
                    icon="mdi-content-save"
                    :label="$t('settings.saveAndReconnect')"
                    :disable="!isServerAddress(desktopServerUrl)"
                    @click="saveDesktopServerUrl"
                  />
                </q-card-section>
              </q-card>
            </div>

            <!--
      Desktop only. The report is assembled by the shell, which is the only place
      that can read mpv's log files; a browser has no such thing, so the section
      would be an empty promise.
    -->
            <q-card flat bordered class="q-mt-lg">
              <q-card-section>
                <div class="text-h6">{{ $t('desktopReport.title') }}</div>
                <div class="text-caption text-grey-6 q-mt-xs">
                  {{ $t('desktopReport.subtitle') }}
                </div>
              </q-card-section>
              <q-card-actions>
                <q-btn
                  outline
                  color="primary"
                  icon="mdi-bug-outline"
                  :label="$t('desktopReport.title')"
                  @click="showDesktopReport = true"
                />
              </q-card-actions>
            </q-card>
          </template>
          <keep-alive>
            <HomeSection v-if="active === 'home'" />
          </keep-alive>
          <DesktopUpdatesSection v-if="isDesktop && active === 'updates'" />
          <PlaybackSection v-if="active === 'playback'" />
          <q-card v-if="active === 'playback'" flat bordered class="q-mb-lg">
            <q-card-section>
              <div class="row items-center q-gutter-sm q-mb-sm">
                <q-icon name="mdi-shield-account" size="sm" />
                <span class="text-h6">{{ t('settings.parentalControl') }}</span>
                <q-badge v-if="account.parental_max_age !== undefined" color="grey-9">
                  {{ ageLimitLabel(account.parental_max_age, t) }}
                </q-badge>
              </div>
              <p class="text-body2 q-mb-xs">{{ t('settings.ageManaged') }}</p>
              <p class="text-caption text-grey-5 q-mb-none">
                {{ t('settings.parentalControlDescription') }}
              </p>
            </q-card-section>
          </q-card>
          <AppearanceSection v-if="active === 'appearance'" />
          <GamingSection v-if="active === 'gaming'" />
          <DevicesSection
            v-if="active === 'devices'"
            ref="devicesSection"
            :review="typeof route.query.device === 'string' ? route.query.device : ''"
            @current-device-removed="onCurrentDeviceRemoved"
          />
        </template>
      </section>
    </div>
    <DesktopReportDialog v-if="isDesktop" v-model="showDesktopReport" />
  </q-page>
</template>

<script setup>
import { ageLimitLabel, getDisplayName } from 'src/utils/userDisplay'
import { ref, computed, onMounted, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { Dialog, Notify } from 'quasar'
import { useI18n } from 'vue-i18n'
import { settingsDateFormatter } from 'src/composables/useMediaFormatters'
import { loadLocale } from 'src/i18n'
import { useAuthStore } from 'src/stores/auth'
import { useSettingsStore } from 'src/stores/settings'
import { getCurrentUser } from 'src/services/socialService'
import { deleteUser, updateUser, updateUserPassword } from 'src/services/accessAdminService'
import { getServerUrl } from 'src/utils/authStorage'
import { isServerAddress } from 'src/utils/serverAddress'
import { selectPairingProfile } from 'src/utils/desktopConnection'
import { isDesktopApp, reloadDesktopWindow } from 'src/utils/desktopPlatform'
import { logger } from 'src/utils/logger'
import AvatarField from 'src/components/user-settings/AvatarField.vue'
import AppearanceSection from 'src/components/user-settings/AppearanceSection.vue'
import ApproveDevice from 'src/components/user-settings/ApproveDevice.vue'
import UserAvatar from 'src/components/UserAvatar.vue'
import FormBanner from 'src/components/FormBanner.vue'
import LanguagePrioritySelector from 'src/components/LanguagePrioritySelector.vue'
import DesktopUpdatesSection from 'src/components/user-settings/DesktopUpdatesSection.vue'
import DevicesSection from 'src/components/user-settings/DevicesSection.vue'
import { usePageTitle } from 'src/composables/usePageTitle'
import SettingsHeading from 'src/components/user-settings/SettingsHeading.vue'
import DesktopReportDialog from 'src/components/DesktopReportDialog.vue'
import PlaybackSection from 'src/components/user-settings/PlaybackSection.vue'
import HomeSection from 'src/components/user-settings/HomeSection.vue'
import GamingSection from 'src/components/user-settings/GamingSection.vue'
import { MEDIA_LANGUAGES, SUBTITLE_LANGUAGES, UI_LANGUAGES } from 'src/utils/mediaLanguages'

const { t, locale, setLocaleMessage, availableLocales } = useI18n({ useScope: 'global' })
const formatDate = settingsDateFormatter({ locale, t })
const authStore = useAuthStore()
const settingsStore = useSettingsStore()

const isDesktop = isDesktopApp()
// The report dialog's visibility. Only reachable on the desktop; the section
// that opens it is behind the same flag.
const showDesktopReport = ref(false)
const desktopServerUrl = ref(isDesktop ? getServerUrl() : '')

// State
const userInfo = ref({})
const devicesSection = ref(null)
const fetchingProfile = ref(true)
const profileError = ref(false)
const route = useRoute()
const router = useRouter()
const groups = computed(() =>
  [
    {
      label: 'myAccount',
      items: [
        { key: 'profile', icon: 'mdi-account-outline' },
        { key: 'history', icon: 'mdi-history', to: '/history', label: 'viewingHistory.title' },
        { key: 'security', icon: 'mdi-shield-lock-outline' },
        { key: 'devices', icon: 'mdi-devices' },
        ...(settingsStore.isSubscriptionsEnabled
          ? [
              {
                key: 'membership',
                icon: 'mdi-wallet-membership',
                to: '/membership',
                label: 'userMenu.membership',
              },
            ]
          : []),
        ...(authStore.isAdmin
          ? [
              {
                key: 'administration',
                icon: 'mdi-cogs',
                to: '/admin',
                label: 'userMenu.administration',
              },
            ]
          : []),
        ...(isDesktop ? [{ key: 'connection', icon: 'mdi-server-network' }] : []),
      ],
    },
    {
      label: 'connections',
      items: [
        ...(settingsStore.isFriendsEnabled
          ? [
              {
                key: 'friends',
                icon: 'mdi-account-group-outline',
                to: '/friends',
                label: 'userMenu.friends',
              },
            ]
          : []),
        ...(settingsStore.isInvitesEnabled
          ? [
              {
                key: 'invitations',
                icon: 'mdi-account-plus-outline',
                to: '/invite-a-friend',
                label: 'userMenu.inviteFriends',
              },
            ]
          : []),
      ],
    },
    {
      label: 'preferences',
      items: [
        { key: 'home', icon: 'mdi-home-outline' },
        { key: 'appearance', icon: 'mdi-palette-outline' },
        { key: 'language', icon: 'mdi-translate' },
        { key: 'playback', icon: 'mdi-play-circle-outline' },
        { key: 'gaming', icon: 'mdi-controller' },
        ...(isDesktop ? [{ key: 'updates', icon: 'mdi-update' }] : []),
      ],
    },
  ].filter((group) => group.items.length),
)
const selected = computed(() =>
  groups.value.some((group) =>
    group.items.some((item) => !item.to && item.key === route.query.section),
  ),
)
const active = computed(() => (selected.value ? route.query.section : 'profile'))
usePageTitle(() => (selected.value ? 'settings.' + active.value : null))
const sectionHints = {
  appearance: 'settings.colors.hint',
  home: 'settings.homeHint',
  gaming: 'settings.gamingDescription',
  playback: 'settings.playbackDescription',
  language: 'settings.languageDescription',
}
const needsAccount = computed(() =>
  ['profile', 'security', 'language', 'playback'].includes(active.value),
)
const account = computed(() => (userInfo.value.guid ? userInfo.value : authStore.user || {}))
const displayName = computed(() =>
  getDisplayName(account.value, account.value.username || t('settings.profile')),
)
const updating = ref(false)
const updatingLanguages = ref(false)
const originalProfileData = ref({})
const photoChange = ref(undefined)
const readingPhoto = ref(false)

// Password change state
const changingPassword = ref(false)
const showCurrentPassword = ref(false)
const showNewPassword = ref(false)
const passwordForm = ref({ currentPassword: '', newPassword: '', confirmPassword: '' })

function resetPassword() {
  passwordForm.value = { currentPassword: '', newPassword: '', confirmPassword: '' }
  showCurrentPassword.value = false
  showNewPassword.value = false
}

watch(active, (_, previous) => {
  if (previous === 'security') resetPassword()
})

// Language settings
const selectedUiLanguage = ref('en-US')
const selectedAudioLanguages = ref(['en'])
const selectedSubtitleLanguage = ref(null)
const availableUiLanguages = UI_LANGUAGES
const availableMediaLanguages = MEDIA_LANGUAGES
const availableSubtitleLanguages = SUBTITLE_LANGUAGES

// Profile form

const profileForm = ref({
  first_name: '',
  last_name: '',
  email: '',
  preferred_username: '',
})

// Computed
const isOIDCUser = computed(() => {
  return !!userInfo.value.oidc_linked
})

const hasProfileChanges = computed(() => {
  return (
    photoChange.value !== undefined ||
    profileForm.value.first_name !== originalProfileData.value.first_name ||
    profileForm.value.last_name !== originalProfileData.value.last_name ||
    profileForm.value.email !== originalProfileData.value.email ||
    profileForm.value.preferred_username !== originalProfileData.value.preferred_username
  )
})

// Language methods
async function updateLanguageSettings() {
  updatingLanguages.value = true
  try {
    await authStore.updateLanguageSettings({
      ui_language: selectedUiLanguage.value,
      audio_languages: selectedAudioLanguages.value,
      subtitle_language: selectedSubtitleLanguage.value,
    })

    if (settingsStore.availableLanguages.some((l) => l.value === selectedUiLanguage.value)) {
      settingsStore.setLanguage(selectedUiLanguage.value)
      const target = selectedUiLanguage.value
      if (!availableLocales.includes(target)) {
        const loaded = await loadLocale(target)
        if (loaded) setLocaleMessage(target, loaded)
      }
      locale.value = target
    }
  } catch (error) {
    logger.error('Failed to update language settings:', error)
  } finally {
    updatingLanguages.value = false
  }
}

// Playback / Gaming preferences — handled by PlaybackSection / GamingSection components

// Change password
async function changePassword() {
  changingPassword.value = true
  try {
    await updateUserPassword(userInfo.value.guid, {
      current_password: passwordForm.value.currentPassword,
      new_password: passwordForm.value.newPassword,
    })

    resetPassword()
    Notify.create({ type: 'positive', message: t('settings.passwordChanged') })
    onCurrentDeviceRemoved()
  } catch (error) {
    Notify.create({ type: 'negative', message: t('settings.passwordChangeError') })
    logger.error('Error changing password:', error)
  } finally {
    changingPassword.value = false
  }
}

// Methods
async function loadUserInfo() {
  fetchingProfile.value = true
  profileError.value = false
  try {
    const data = await getCurrentUser()
    userInfo.value = data
    photoChange.value = undefined
    if (authStore.user?.guid === data.guid) authStore.user.picture = data.picture

    // Initialize profile form
    profileForm.value = {
      first_name: data.first_name || '',
      last_name: data.last_name || '',
      email: data.email || '',
      preferred_username: data.preferred_username || '',
    }

    // Store original data for comparison
    originalProfileData.value = { ...profileForm.value }

    // Load language settings from user data
    selectedUiLanguage.value = data.ui_language || 'en-US'
    selectedAudioLanguages.value =
      data.audio_languages || (data.audio_language ? [data.audio_language] : ['en'])
    selectedSubtitleLanguage.value = data.subtitle_language || null

    // Playback / Gaming preferences are loaded by their own section components
  } catch (error) {
    profileError.value = true
    logger.error('Failed to load user info:', error)
  } finally {
    fetchingProfile.value = false
  }
}

async function updateProfile() {
  if (updating.value || readingPhoto.value || !hasProfileChanges.value) return
  updating.value = true

  try {
    const owner = userInfo.value.guid
    const payload = { ...profileForm.value }
    if (photoChange.value !== undefined) payload.avatar = photoChange.value
    const data = await updateUser(owner, payload)
    if (authStore.user?.guid !== owner) return
    const awaitingEmail = data.email.toLowerCase() !== profileForm.value.email.toLowerCase()
    profileForm.value.email = data.email
    userInfo.value = { ...userInfo.value, ...profileForm.value, picture: data.picture }
    photoChange.value = undefined
    authStore.user = userInfo.value
    Notify.create({
      type: 'positive',
      message: t(awaitingEmail ? 'settings.emailConfirmationSent' : 'settings.profileUpdated'),
    })
    originalProfileData.value = { ...profileForm.value }
  } catch (error) {
    Notify.create({
      type: 'negative',
      message: t(
        error.response?.status === 503
          ? 'settings.emailDeliveryFailed'
          : 'settings.profileUpdateError',
      ),
    })
    logger.error('Failed to update profile:', error.response?.status)
  } finally {
    updating.value = false
  }
}

function resetProfileForm() {
  photoChange.value = undefined
  profileForm.value = { ...originalProfileData.value }
}

function confirmLogout() {
  Dialog.create({
    title: t('userMenu.logoutConfirmTitle'),
    message: t('userMenu.logoutConfirmMessage'),
    cancel: true,
    persistent: true,
  }).onOk(async () => {
    try {
      await authStore.logout()
      await router.replace('/auth/login')
    } catch (error) {
      logger.error('Logout error:', error)
    }
  })
}

// Device management — delegated to DevicesSection component
function onCurrentDeviceRemoved() {
  authStore.clearAuthState().then(() => router.replace('/auth/login'))
}

function confirmDeleteAccount() {
  Dialog.create({
    title: t('settings.deleteAccountTitle'),
    message: t('settings.deleteAccountMessage'),
    cancel: {
      flat: true,
      label: t('common.cancel'),
    },
    ok: {
      flat: true,
      label: t('settings.deleteAccountConfirm'),
      color: 'negative',
    },
    persistent: true,
  }).onOk(async () => {
    try {
      await deleteUser(authStore.user.guid)
      await authStore.logout()
    } catch (error) {
      logger.error('Failed to delete account:', error)
      Dialog.create({
        title: t('settings.deleteAccountTitle'),
        message: t('settings.deleteAccountError'),
      })
    }
  })
}

// Lifecycle
onMounted(() => {
  loadUserInfo()
})

async function saveDesktopServerUrl() {
  const url = desktopServerUrl.value.trim().replace(/\/+$/, '')
  if (!isServerAddress(url)) return
  try {
    await selectPairingProfile(url)
    reloadDesktopWindow()
  } catch {
    Notify.create({ type: 'negative', message: t('auth.serverAddressInvalid') })
  }
}
</script>

<style lang="scss" scoped>
.account-page {
  padding: clamp(18px, 3vw, 48px) var(--library-gutter) 60px;
  color: #f5f6f8;
  background: #000;
  --line: #ffffff17;
  --muted: #a4a8b2;
  --accent: var(--streamarr-primary-ink, #82bcff);
}
.account-layout {
  margin: 0 auto;
  max-width: 1180px;
  display: grid;
  grid-template-columns: minmax(272px, 27%) minmax(0, 1fr);
  gap: clamp(28px, 4vw, 58px);
  align-items: start;
}
.account-menu {
  position: sticky;
  top: 88px;
  max-height: calc(100dvh - 116px);
  overflow-y: auto;
  scrollbar-width: thin;
  overscroll-behavior: contain;
  padding: 2px 6px 6px 2px;
  min-width: 0;
}
.identity {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 14px;
  border: 1px solid var(--line);
  border-radius: 16px;
  background: #101113;
}
.account-signout {
  min-height: 46px;
  margin-top: 20px;
  color: #ffaaa7;
  border: 1px solid var(--line);
  border-radius: 12px;
}
.identity-copy {
  min-width: 0;
  flex: 1;
  strong,
  span {
    display: block;
  }
  strong {
    font-size: 16px;
  }
  span {
    color: var(--muted);
    font-size: 13px;
  }
}
.nav-group {
  margin-top: 24px;
  h2 {
    margin: 0 12px 9px;
    font-size: 12px;
    line-height: 1.6;
    letter-spacing: 1px;
    text-transform: uppercase;
    color: var(--muted);
    font-weight: 600;
  }
  a {
    display: flex;
    align-items: center;
    padding: 12px;
    gap: 13px;
    min-height: 48px;
    border-radius: 10px;
    font-size: 15px;
    font-weight: 500;
    color: #d5d7de;
    text-decoration: none;
    .q-icon:last-child {
      margin-left: auto;
      opacity: 0.45;
    }
    &:hover {
      background: #ffffff0d;
    }
    &.chosen {
      background: color-mix(in srgb, var(--accent) 15%, #000);
      color: var(--accent);
    }
    &:focus-visible {
      outline: 2px solid var(--accent);
      outline-offset: 2px;
    }
  }
}
.return-link {
  display: none;
}
.account-content {
  min-width: 0;
  :deep(.q-card) {
    background: #101113;
    border: 1px solid var(--line);
    border-radius: 16px;
    box-shadow: none;
  }
  :deep(.q-card__section--vert) {
    padding: clamp(16px, 2vw, 24px);
  }
  :deep(.q-card__actions) {
    padding: 0 18px 18px;
  }
  :deep(.text-h6) {
    font-size: 17px;
    line-height: 1.4;
    font-weight: 600;
  }
  :deep(.text-h6 > .q-icon:first-child) {
    color: var(--accent);
  }
  :deep(.text-grey-6),
  :deep(.text-grey-7) {
    color: var(--muted) !important;
  }
  :deep(.q-field--outlined .q-field__control) {
    border-radius: 10px;
    background: #ffffff03;
  }
  :deep(.q-field--dense:not(.q-field--auto-height) .q-field__control),
  :deep(.q-field--dense .q-field__marginal) {
    height: 46px;
  }
  :deep(.q-field--dense.q-field--auto-height .q-field__control),
  :deep(.q-field--dense.q-field--auto-height .q-field__native) {
    min-height: 46px;
  }
  :deep(.q-field--dense .q-field__label) {
    top: 13px;
  }
  :deep(.q-field--outlined .q-field__control:before) {
    border-color: #ffffff30;
  }
  :deep(.q-field__bottom) {
    padding: 6px 2px 0;
    line-height: 1.4;
  }
  :deep(.q-btn:not(.q-btn--round)) {
    border-radius: 9px;
    text-transform: none;
    min-height: 40px;
    letter-spacing: normal;
  }
  :deep(.q-toggle__inner--truthy),
  :deep(.q-checkbox__inner--truthy),
  :deep(.q-slider) {
    color: var(--accent);
  }
  :deep(.q-toggle__label) {
    line-height: 1.4;
  }
  :deep(.q-toggle__inner--truthy .q-toggle__track) {
    opacity: 0.42;
  }
  :deep(.q-btn.bg-primary:not(.q-btn--round)) {
    background: var(--streamarr-primary-fill, var(--accent)) !important;
    color: var(--streamarr-on-primary, #0c1522) !important;
    box-shadow: none;
  }
  :deep(.text-negative .q-icon) {
    color: inherit;
  }
  .border-negative {
    border-color: #fa707040;
  }
}
.profile-form {
  display: grid;
  gap: 20px;
}
.profile-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}
.facts {
  margin: 0;
  > div {
    display: flex;
    align-items: baseline;
    gap: 10px;
    justify-content: space-between;
    padding: 12px 0;
  }
  > div + div {
    border-top: 1px solid var(--line);
  }
  > div:last-child {
    padding-bottom: 0;
  }
  dt {
    color: var(--muted);
  }
  dd {
    margin: 0;
    text-align: right;
    overflow-wrap: anywhere;
  }
  .user-id {
    font: 13px monospace;
    color: #c5c8cf;
    user-select: all;
  }
}
.status-point {
  display: inline-block;
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: #888;
  margin-right: 4px;
}
.online {
  background: #52d9a1;
}
@media (max-height: 680px) {
  .account-menu {
    position: static;
    max-height: none;
    overflow: visible;
    padding: 0;
  }
}
@media (max-width: 820px) {
  .account-layout {
    display: block;
  }
  .account-menu {
    position: static;
    max-height: none;
    overflow: visible;
    padding: 0;
  }
  .has-selection .account-menu,
  .account-layout:not(.has-selection) .account-content {
    display: none;
  }
  .nav-group {
    h2 {
      margin-left: 2px;
    }
    a,
    a.chosen {
      border-radius: 0;
      color: inherit;
      background: #101113;
      min-height: 53px;
      padding: 13px 15px;
      border-inline: 1px solid var(--line);
    }
    a:first-of-type {
      border-radius: 14px 14px 0 0;
      border-top: 1px solid var(--line);
    }
    a:last-of-type {
      border-radius: 0 0 14px 14px;
      border-bottom: 1px solid var(--line);
    }
    a + a {
      border-top: 1px solid var(--line);
    }
    a .q-icon:first-child {
      color: var(--accent);
    }
  }
  .return-link {
    display: inline-flex;
    align-items: center;
    color: var(--accent);
    text-decoration: none;
    font-weight: 500;
    min-height: 44px;
    margin: -8px 0 10px -6px;
  }
}
@media (max-width: 530px) {
  .facts > div {
    flex-direction: column;
    gap: 4px;
  }
  .facts dd {
    text-align: left;
    max-width: 100%;
  }
  .profile-actions :deep(.q-btn) {
    flex: 1 1 auto;
    min-height: 42px;
  }
}
</style>
