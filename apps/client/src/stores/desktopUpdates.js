import { defineStore } from 'pinia'
import { LocalStorage } from 'quasar'
import { Channel, invoke } from '@tauri-apps/api/core'
import { isDesktopApp } from 'src/utils/desktopPlatform'
import { getSystemSettings } from 'src/services/systemAdminService'

const PREFERENCE = 'streamarr.desktop.updates'
const CHECK_INTERVAL = 6 * 60 * 60 * 1000
const RETRY_INTERVAL = 30 * 60 * 1000
const channels = ['stable', 'beta']

async function readPolicy() {
  const { desktop_update: policy } = await getSystemSettings()
  if (typeof policy?.minimum !== 'string' || typeof policy?.recommended !== 'string') {
    throw new Error('serverPolicy')
  }
  return { minimum: policy.minimum, recommended: policy.recommended }
}

function failureCode(issue) {
  return typeof issue === 'string'
    ? issue
    : issue?.message === 'serverPolicy'
      ? 'serverPolicy'
      : 'offline'
}

export const useDesktopUpdates = defineStore('desktopUpdates', {
  state() {
    const saved = LocalStorage.getItem(PREFERENCE)
    const current = process.env.STREAMARR_VERSION
    return {
      current,
      channel: channels.includes(saved?.channel)
        ? saved.channel
        : current?.includes('-beta.')
          ? 'beta'
          : 'stable',
      automatic: saved?.automatic !== false,
      status: 'idle',
      progress: 0,
      version: null,
      issue: null,
      deferred: null,
      nextCheck: 0,
      playback: false,
      confirm: false,
      connected: false,
      generation: 0,
      server: null,
      belowMinimum: false,
    }
  },

  getters: {
    pending: (state) => ['checking', 'downloading', 'installing'].includes(state.status),
    blocked() {
      return !this.connected || this.playback || this.pending
    },
  },

  actions: {
    connection(active) {
      this.connected = active
      if (active) return
      this.generation++
      this.status = 'idle'
      this.nextCheck = 0
      this.version = this.issue = this.deferred = this.server = null
      this.confirm = this.belowMinimum = false
    },

    preferences(channel, automatic) {
      if (this.pending || !channels.includes(channel)) return
      if (this.channel !== channel) {
        this.version = this.issue = this.deferred = null
        this.status = 'idle'
        this.confirm = false
      }
      this.channel = channel
      this.automatic = automatic
      LocalStorage.set(PREFERENCE, { channel, automatic })
      this.nextCheck = 0
      return this.checkIfDue()
    },

    checkIfDue() {
      if (this.automatic && Date.now() >= this.nextCheck && !this.confirm) return this.check()
    },

    async check() {
      if (!isDesktopApp() || this.blocked) return
      const generation = this.generation
      this.issue = null
      this.status = 'checking'
      this.progress = 0
      try {
        const server = await readPolicy()
        if (generation !== this.generation) return
        if (this.playback) {
          this.status = 'idle'
          return
        }
        const progress = new Channel()
        progress.onmessage = (value) => {
          if (generation === this.generation && ['checking', 'downloading'].includes(this.status)) {
            this.status = 'downloading'
            this.progress = value
          }
        }
        const result = await invoke('check_for_update', { channel: this.channel, server, progress })
        if (generation !== this.generation) return
        this.version = result.version
        this.server = server
        this.belowMinimum = result.belowMinimum
        this.status = this.version ? 'ready' : 'current'
        this.nextCheck = Date.now() + CHECK_INTERVAL
        this.confirm = !!this.version && this.version !== this.deferred
      } catch (issue) {
        if (generation !== this.generation) return
        this.version = this.server = null
        this.belowMinimum = this.confirm = false
        this.status = 'error'
        this.issue = failureCode(issue)
        this.nextCheck = Date.now() + RETRY_INTERVAL
      }
    },

    later() {
      if (this.status === 'installing') return
      this.confirm = false
      this.deferred = this.version
    },

    async install() {
      if (!isDesktopApp() || !this.confirm || this.blocked || !this.version) return
      const generation = this.generation
      this.status = 'installing'
      this.issue = null
      try {
        // A server can be upgraded or rolled back while the prompt is open.
        const server = await readPolicy()
        if (generation !== this.generation) return
        if (this.playback) {
          this.status = 'ready'
          return
        }
        await invoke('install_desktop_update', {
          channel: this.channel,
          version: this.version,
          server,
        })
      } catch (issue) {
        if (generation !== this.generation) return
        this.issue = failureCode(issue)
        this.status = 'ready'
        if (['notReady', 'serverPolicy'].includes(this.issue)) {
          this.status = 'error'
          this.confirm = this.belowMinimum = false
          this.version = this.server = null
          this.nextCheck = Date.now() + RETRY_INTERVAL
        }
      }
    },
  },
})
