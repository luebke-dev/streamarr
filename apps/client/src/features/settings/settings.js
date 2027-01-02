import { supportsBilling } from 'src/platform/distribution'
import { defineStore } from 'pinia'
import { LocalStorage } from 'quasar'
import { AVAILABLE_LOCALES, resolveUiLocale } from 'src/i18n'
import { UI_LANGUAGES } from 'src/shared/utils/mediaLanguages'
import { api } from 'src/shared/api/client'
import { logger } from 'src/shared/utils/logger'
import { listLibraries } from 'src/features/admin/libraries/libraryAdminService'
import { getSystemSettings, saveSystemSettings } from 'src/features/admin/system/systemAdminService'

export const useSettingsStore = defineStore('settings', {
  state: () => ({
    language: resolveUiLocale(LocalStorage.getItem('user-language')),
    // System settings
    siteName: 'Streamarr',
    publicUrl: '',
    siteNameLoaded: false,
    siteNameError: null,
    // Available library plugins
    availableLibraries: [],
    availableLibrariesLoaded: false,
    availableLibrariesError: null,
    // Subscription settings
    subscriptionsEnabled: false,
    subscriptionsLoaded: false,
    subscriptionsError: null,
    registrationEnabled: false,
    registrationLoaded: false,
    registrationError: null,
    // Invite settings
    invitesEnabled: true,
    invitesLoaded: false,
    invitesError: null,
    // Friends settings
    friendsEnabled: false,
    friendsLoaded: false,
    friendsError: null,
  }),

  getters: {
    availableLanguages: () => UI_LANGUAGES,
    currentLanguage: (state) =>
      UI_LANGUAGES.find((lang) => lang.value === state.language) || UI_LANGUAGES[0],
    getSiteName: (state) => state.siteName,
    isSubscriptionsEnabled: (state) => supportsBilling && state.subscriptionsEnabled,
    isInvitesEnabled: (state) => state.invitesEnabled,
    isFriendsEnabled: (state) => state.friendsEnabled,
  },

  actions: {
    // Generic fetch/update for the boolean setting groups that follow the
    // `${prefix}Enabled` / `${prefix}Loaded` / `${prefix}Error` convention.
    async _fetchFlag(prefix, endpoint, field) {
      this[`${prefix}Error`] = null
      try {
        const response = await api.get(endpoint)
        this[`${prefix}Enabled`] = response.data[field]
        this[`${prefix}Loaded`] = true
      } catch (error) {
        this[`${prefix}Error`] = error
        logger.error(`Failed to fetch ${prefix} settings:`, error)
        // Keep default value
      }
    },

    async _updateFlag(prefix, endpoint, field, enabled) {
      try {
        const response = await api.put(endpoint, { [field]: enabled })
        this[`${prefix}Enabled`] = response.data[field]
        return true
      } catch (error) {
        logger.error(`Failed to update ${prefix} settings:`, error)
        throw error
      }
    },

    setLanguage(locale) {
      if (!AVAILABLE_LOCALES.includes(locale)) return
      this.language = locale
      LocalStorage.set('user-language', locale)
    },

    initializeLanguage() {
      this.setLanguage(resolveUiLocale(LocalStorage.getItem('user-language')))
    },

    async fetchSiteName() {
      this.siteNameError = null
      try {
        const data = await getSystemSettings()
        this.siteName = data.site_name || 'Streamarr'
        this.publicUrl = data.app_url || ''
        this.siteNameLoaded = true
      } catch (error) {
        this.siteNameError = error
        logger.error('Failed to fetch site name:', error)
        // Keep default value
      }
    },

    async updateSystemSettings(changes) {
      try {
        const data = await saveSystemSettings(changes)
        this.siteName = data.site_name || 'Streamarr'
        this.publicUrl = data.app_url || ''
        this.siteNameLoaded = true
        this.siteNameError = null
        return true
      } catch (error) {
        logger.error('Failed to update system settings:', error)
        throw error
      }
    },

    async fetchAvailableLibraries() {
      this.availableLibrariesError = null
      try {
        this.availableLibraries = await listLibraries()
        this.availableLibrariesLoaded = true
        logger.debug('[SettingsStore] Configured libraries loaded:', this.availableLibraries)
      } catch (error) {
        this.availableLibrariesError = error
        logger.error('Failed to fetch configured libraries:', error)
        this.availableLibraries = []
      }
    },

    async fetchSubscriptionSettings() {
      if (!supportsBilling) return false
      return this._fetchFlag(
        'subscriptions',
        '/api/settings/subscriptions',
        'subscriptions_enabled',
      )
    },

    async updateSubscriptionSettings(enabled) {
      if (!supportsBilling) return false
      return this._updateFlag(
        'subscriptions',
        '/api/settings/subscriptions',
        'subscriptions_enabled',
        enabled,
      )
    },

    async fetchRegistrationSettings() {
      return this._fetchFlag('registration', '/api/settings/oidc', 'open_registration')
    },

    async updateRegistrationSettings(enabled) {
      return this._updateFlag('registration', '/api/settings/oidc', 'open_registration', enabled)
    },

    async fetchInviteSettings() {
      return this._fetchFlag('invites', '/api/settings/invites', 'invites_enabled')
    },

    async updateInviteSettings(enabled) {
      return this._updateFlag('invites', '/api/settings/invites', 'invites_enabled', enabled)
    },

    async fetchFriendsSettings() {
      return this._fetchFlag('friends', '/api/settings/friends', 'friends_enabled')
    },

    async updateFriendsSettings(enabled) {
      return this._updateFlag('friends', '/api/settings/friends', 'friends_enabled', enabled)
    },
  },
})
