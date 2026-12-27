import { defineStore } from 'pinia'
import { markRaw } from 'vue'
import { createPlaybackRetry, transportFailure } from 'src/features/playback/usePlaybackRetry'
import { LocalStorage } from 'quasar'
import { api } from 'src/shared/api/client'
import { audioSample, describeAudio } from 'src/features/playback/progress/playbackSample'
import { saveViewingHistory } from 'src/features/playback/progress/historyApi'
import { getAudioFileUrl } from 'src/features/playback/usePlay'
import { formatTime } from 'src/shared/composables/useMediaFormatters'
import { logger } from 'src/shared/utils/logger'
import { bindAudio, musicLevels, playbackVolume, releaseAudioUrl, unloadAudio } from './audioElements'
import { createTransitions } from './audioTransitions'
import { resolveAudioUrl } from './audioSource'
import { fetchMix } from './listening'
import { groupAlbumTracks, localSong, playerTrack, MAX_REMOTE_TRACKS } from 'src/features/music/musicTracks'

export const useAudioPlayerStore = defineStore('audioPlayer', {
  state: () => ({
    expanded: false,
    // Current track info
    bookSpeed: 1,
    sleepMinutes: 0,
    _sleepTimer: null,
    currentTrack: null, // { guid, title, artist, albumTitle, albumArt, duration, mediaGuid }
    // Playback state
    isPlaying: false,
    currentTime: 0,
    duration: 0,
    volume: LocalStorage.getItem('audio-player-volume') ?? 0.8,
    audibleVolume: 0.8,
    // Queue
    queue: [],
    queueIndex: -1,
    queueStep: 1, // Index order cannot express direction across shuffle or repeat.
    // Shuffle back-history: indices of tracks played, so Previous can retrace
    // the shuffled order instead of walking the queue linearly
    _shuffleHistory: [],
    _upcoming: [],
    // Repeat / shuffle
    repeat: LocalStorage.getItem('audio-player-repeat') || 'off', // 'off', 'all', 'one'
    shuffle: LocalStorage.getItem('audio-player-shuffle') || false,
    // UI state
    isVisible: false,
    isLoading: false,
    error: null, // terminal playback failures only
    requestedTrack: null,
    downloadProgress: null,
    statusMessage: null, // transient status text (e.g. "still downloading")
    lyrics: null,
    lyricsStatus: 'idle',
    // Audio element reference (managed outside Vue reactivity)
    _audio: null,
    _transitions: null,
    listening: musicLevels(),
    radioSeed: null,
    _radio: null,
    _recovery: null,
    _loadId: 0,
    _playbackId: null,
    _fromStart: false,
    _lastProgressReport: null,
    _reportedSecond: null,
    _requestedStart: 0,
  }),

  getters: {
    hasTrack: (state) => state.currentTrack !== null,
    progress: (state) => (state.duration > 0 ? state.currentTime / state.duration : 0),
    hasNext: (state) => {
      if (!state.queue.length) return false
      if (state.currentTrack?.bookGuid) return state.queueIndex < state.queue.length - 1
      return state.repeat === 'all' || (state.shuffle
        ? state._upcoming.length > 0
        : state.queueIndex < state.queue.length - 1)
    },
    nextSongIndex(state) {
      if (!state.currentTrack || state.currentTrack.bookGuid || !state.queue.length) return null
      if (state.repeat === 'one') return state.queueIndex
      if (state.shuffle) return state._upcoming[0] ?? null
      if (state.queueIndex + 1 < state.queue.length) return state.queueIndex + 1
      return state.repeat === 'all' ? 0 : null
    },
    hasPrevious: (state) => state.currentTime > 3 || state.hasPreviousTrack,
    hasPreviousTrack: (state) => (state.currentTrack?.bookGuid
      ? state.queueIndex > 0
      : state.shuffle
        ? state._shuffleHistory.length > 0
        : state.queueIndex > 0 || state.repeat === 'all'),
    playOrder: (state) => state.shuffle && !state.currentTrack?.bookGuid
      ? [...state._shuffleHistory, state.queueIndex, ...state._upcoming].filter((i) => state.queue[i])
      : state.queue.map((_, index) => index),
    formattedCurrentTime: (state) => formatTime(state.currentTime),
    formattedDuration: (state) => formatTime(state.duration),
  },

  actions: {
    /**
     * Initialize the audio element (call once on app mount)
     */
    init() {
      if (this._audio) return
      this._recovery = markRaw(createPlaybackRetry())
      this._audio = markRaw(new Audio())
      this._audio.volume = this.volume
      this._transitions = markRaw(createTransitions(this))
      bindAudio(this, this._audio)
    },

    configureMusic(prefs) {
      this.listening = musicLevels(prefs)
      if (!this.listening.continuous) this._transitions?.reset()
      if (!this.listening.autoplay && !this.radioSeed) this._cancelRadio()
      this._transitions?.adjustVolume()
      this._transitions?.tick()
    },

    _handleAudioError() {
      this._transitions?.reset()
      const reconnecting = this.statusMessage === 'reconnecting'
      const network = transportFailure({ code: this._audio.error?.code })
      if (this.currentTrack && this.isPlaying && (network || reconnecting)) {
        const loadId = this._loadId
        if (this._recovery.schedule(() => this._reopenStream(loadId))) {
          this.statusMessage = 'reconnecting'
          this.isLoading = true
          return
        }
      }
      this._recovery.cancel()
      this.statusMessage = null
      this.error = 'unavailable'
      this.isLoading = this.isPlaying = false
    },

    async _reopenStream(loadId) {
      const current = () => this._loadId === loadId && this.statusMessage === 'reconnecting'
      if (!current()) return
      // Only reopen the authorized media URL. A second POST to /play could
      // start a download. Retain the last good time while the element resets.
      const audio = this._audio
      try {
        audio.load()
        audio.playbackRate = this.currentTrack.bookGuid ? this.bookSpeed : 1
        audio.currentTime = this.currentTime
        await audio.play()
      } catch {
        if (current()) this._handleAudioError()
      }
    },

    /**
     * Play a single track immediately.
     * @param {Object} track - Track info: { guid, title, artist, albumTitle, albumArt, duration }
     * @param {Array} [albumTracks] - Optional: full album track list for queueing
     */
    async play(track, albumTracks = null, start = 0, index = null, options = {}) {
      this.init()
      this._flushProgress()
      this.error = null
      this.statusMessage = null
      this._shuffleHistory = []

      if (albumTracks && albumTracks.length > 0) {
        this.queue = [...albumTracks]
        this.queueIndex = albumTracks[index]?.guid === track.guid ? index : albumTracks.findIndex((t) => t.guid === track.guid)
        if (this.queueIndex === -1) {
          this.queue.unshift(track)
          this.queueIndex = 0
        }
      } else {
        this.queue = [track]
        this.queueIndex = 0
      }

      this.radioSeed = options.radio_seed || null
      const { order, repeat } = options
      const valid = Array.isArray(order) && order.length === this.queue.length &&
        order.every(i => Number.isInteger(i) && this.queue[i]) && new Set(order).size === order.length
      if (['all', 'off', 'one'].includes(repeat)) {
        this.repeat = repeat
        this.shuffle = valid
      }
      if (valid) {
        this.shuffle = true
        const current = order.indexOf(this.queueIndex)
        this._shuffleHistory = order.slice(0, current)
        this._upcoming = order.slice(current + 1)
      } else {
        this._resetShuffle(track)
      }
      await this._loadAndPlay(track, { start, initialUrl: options.initialUrl })
    },

    async playBook(bookGuid, playback, saved, livePosition = null, liveChapter = null) {
      const tracks = playback.book_tracks.map(({ id, title }) => ({
        guid: id, title, bookGuid, albumTitle: playback.book_title,
      }))
      const resume = saved?.reading_cfi?.split(':')
      const savedChapter = resume?.[0] === 'audio' && !saved.is_completed ? resume[1] : null
      const index = tracks.findIndex(track => track.guid === (liveChapter || savedChapter))
      if (liveChapter && index < 0) return
      const track = tracks[Math.max(0, index)]
      if (!track) return
      const url = playback.media_source_id === track.guid ? getAudioFileUrl(playback.token) : null
      if (url) describeAudio(track, playback)
      // The source may have changed chapters since its last saved bookmark.
      const offset = index >= 0 && track.guid === savedChapter ? Number(resume[2]) : 0
      const seconds = Number.isFinite(livePosition) && livePosition >= 0 ? livePosition : offset
      await this.play(track, tracks, seconds, Math.max(0, index), { initialUrl: url })
    },

    setBookSpeed(speed) {
      this.bookSpeed = speed
      if (this.currentTrack?.bookGuid) this._audio.playbackRate = speed
    },

    setSleepTimer(minutes) {
      clearTimeout(this._sleepTimer)
      this.sleepMinutes = minutes
      if (minutes) this._sleepTimer = setTimeout(() => {
        this.sleepMinutes = 0
        if (this.currentTrack) this.pause()
      }, minutes * 60000)
    },

    /**
     * Play all tracks from an album
     * @param {Array} tracks - Array of track objects
     */
    async playAlbum(tracks) {
      if (tracks?.length) await this.play(tracks[0], tracks)
    },

    addToQueue(tracks, next = false) {
      if (!this.currentTrack || this.currentTrack.bookGuid) return
      const items = (Array.isArray(tracks) ? tracks : [tracks]).filter((item) => item?.guid && !item.bookGuid)
      if (!items.length) return
      if (next) this._transitions?.invalidate()
      const at = next ? this.queueIndex + 1 : this.queue.length
      this.queue.splice(at, 0, ...items)
      if (this.shuffle) {
        const shift = (i) => i >= at ? i + items.length : i
        this._shuffleHistory = this._shuffleHistory.map(shift)
        const indices = items.map((_, i) => at + i)
        const remaining = this._upcoming.map(shift)
        this._upcoming = next ? [...indices, ...remaining] : [...remaining, ...indices]
      }
    },

    /**
     * Internal: load a track's audio source and start playback
     */
    async _loadAndPlay(track, { start = 0, initialUrl = null, step = 1 } = {}) {
      this._transitions?.reset()
      this._cancelRadio()
      this.queueStep = step
      this._recovery?.cancel()
      this._flushProgress()
      const loadId = ++this._loadId
      this.error = this.statusMessage = null
      this.downloadProgress = null
      // A new selection owns the queue immediately. Never play or report
      // the previous title while waiting for the selected download.
      if (this.currentTrack) {
        if (Boolean(this.currentTrack.bookGuid) !== Boolean(track.bookGuid)) this.setSleepTimer(0)
        this.currentTrack = null
        unloadAudio(this._audio)
      }
      this.isPlaying = false
      this.currentTime = this.duration = 0
      this.requestedTrack = track
      this._requestedStart = start
      this.lyrics = null
      this.lyricsStatus = 'idle'
      this.isLoading = true
      this.isVisible = true

      try {
        const audioUrl = initialUrl || await this._getAudioUrl(track, loadId)
        if (loadId !== this._loadId) {
          releaseAudioUrl(audioUrl)
          return
        }
        if (!audioUrl) {
          this.error ||= 'unavailable'
          this.statusMessage = null
          this.isLoading = false
          return
        }

        // Now switch to the new track
        this.requestedTrack = null
        this.currentTrack = track
        this.duration = track.duration || 0
        this.currentTime = Number.isFinite(start) && start > 0 ? start : 0
        this._beginListen()
        this._audio.volume = playbackVolume(this)
        this._audio.src = audioUrl
        this._audio.playbackRate = track.bookGuid ? this.bookSpeed : 1
        if (this.currentTime) this._audio.currentTime = this.currentTime
        await this._audio.play()
        if (track.refreshAlbum && loadId === this._loadId) {
          void this._refreshImportedAlbum(track, loadId)
        }
      } catch (err) {
        if (loadId !== this._loadId) return
        logger.error('Failed to play track:', err)
        this.error = 'Failed to play audio'
        this.isLoading = false
      }
    },

    // A single on-demand grab may have imported a complete album. Only
    // expand the original queue, and only with files that are now available.
    async _refreshImportedAlbum(track, loadId) {
      try {
        const { invalidateChildren, getMediaItemChildren } = await import('src/features/library/mediaApi')
        await invalidateChildren(track.refreshAlbum)
        const songs = await getMediaItemChildren(track.refreshAlbum)
        if (loadId !== this._loadId || this.currentTrack?.guid !== track.guid ||
          this.queue.length !== 1 || this.queueIndex !== 0) return
        const local = groupAlbumTracks(songs).flatMap((disc) => disc.tracks)
          .filter((song) => song.media_type === 'SONGS' && song.parent_guid === track.refreshAlbum && localSong(song))
        const index = local.findIndex((song) => song.guid === track.guid)
        if (index < 0 || local.length < 2) return
        this.queue = local.map((song) => song.guid === track.guid ? track : playerTrack(song))
        this.queueIndex = index
        this._resetShuffle(track)
      } catch (error) {
        logger.debug('Imported album queue unavailable', error)
      }
    },

    _getAudioUrl(track, loadId, prefetch = false) {
      return resolveAudioUrl(this, track, loadId, prefetch)
    },

    _cancelRadio() {
      if (this._audio?.ended) this.isPlaying = false
      this._radio?.abort()
      this._radio = null
    },

    _extendRadio() {
      const current = this.currentTrack
      if (!current || current.bookGuid || current.deviceOnly || this.hasNext || this.repeat !== 'off' ||
          (!this.radioSeed && !this.listening.autoplay) || this.queue.length >= MAX_REMOTE_TRACKS) return
      if (this._radio) return this._radio.result
      const controller = markRaw(new AbortController())
      this._radio = controller
      const id = this._loadId
      const seed = this.radioSeed || current.guid
      controller.result = fetchMix('radio', {
        seed, exclude: this.queue.map(t => t.guid), signal: controller.signal,
      }).then(({ tracks }) => {
        if (id !== this._loadId || controller.signal.aborted || this.hasNext ||
            this.repeat !== 'off' || (!this.radioSeed && !this.listening.autoplay)) return
        const next = tracks.slice(0, MAX_REMOTE_TRACKS - this.queue.length)
        if (!next.length) return
        this.addToQueue(next)
        this._transitions?.tick()
      }).catch(() => {}) // Empty or offline radio never interrupts a playing song.
      return controller.result
    },

    pause() {
      this._cancelRadio()
      this._transitions?.pause()
      if (this.statusMessage === 'reconnecting') {
        this._recovery.cancel()
        this.statusMessage = null
        this.isLoading = this.isPlaying = false
        this._flushProgress()
      }
      if (this._audio) this._audio.pause()
    },

    async resume() {
      if (!this._audio || !this.currentTrack) return
      if (this._audio.error) return this.retry()
      const loadId = this._loadId
      try {
        await this._audio.play()
      } catch {
        if (loadId === this._loadId) {
          this.isLoading = false
          this.error = 'unavailable'
        }
      }
    },

    retry() {
      const track = this.requestedTrack || this.currentTrack
      if (track) return this._loadAndPlay(track, { start: this.requestedTrack ? this._requestedStart : this.currentTime })
    },

    togglePlay() {
      if (this.error && !this.isPlaying) return this.retry()
      if (this.isPlaying) {
        this.pause()
      } else {
        this.resume()
      }
    },

    _resetShuffle(track = this.currentTrack) {
      this._shuffleHistory = []
      const order = []
      if (this.shuffle && !track?.bookGuid) {
        for (let i = 0; i < this.queue.length; i++) {
          if (i !== this.queueIndex) order.push(i)
        }
        // Each queue entry occurs once, including deliberate duplicates.
        for (let i = order.length - 1; i > 0; i--) {
          const j = Math.floor(Math.random() * (i + 1))
          const previous = order[i]
          order[i] = order[j]
          order[j] = previous
        }
      }
      this._upcoming = order
    },

    _selectSlot(index) {
      if (this.shuffle && !this.currentTrack?.bookGuid && index !== this.queueIndex) {
        this._shuffleHistory = this._shuffleHistory.filter((i) => i !== index)
        this._upcoming = this._upcoming.filter((i) => i !== index)
        if (this.queueIndex >= 0) this._shuffleHistory.push(this.queueIndex)
      }
      this.queueIndex = index
    },

    async selectQueueIndex(index) {
      if (!Number.isInteger(index) || !this.queue[index]) return
      this._selectSlot(index)
      await this._loadAndPlay(this.queue[index])
    },

    async next() {
      if (!this.hasNext) {
        if (this._audio?.ended) this.isPlaying = false
        return
      }
      if (this.shuffle && !this.currentTrack?.bookGuid) {
        if (!this._upcoming.length) this._resetShuffle()
        await this.selectQueueIndex(this._upcoming[0] ?? 0)
      } else {
        await this.selectQueueIndex((this.queueIndex + 1) % this.queue.length)
      }
    },

    async previous({ skip = false } = {}) {
      // A horizontal swipe always navigates the queue, even mid-track.
      if (skip && !this.hasPreviousTrack) return
      if (!skip && this.currentTime > 3) {
        this.seek(0)
        return
      }

      if (!this.hasPreviousTrack) {
        this.seek(0)
        return
      }
      if (this.shuffle && !this.currentTrack?.bookGuid) {
        this._upcoming.unshift(this.queueIndex)
        this.queueIndex = this._shuffleHistory.pop()
      } else {
        this.queueIndex = this.queueIndex > 0 ? this.queueIndex - 1 : this.queue.length - 1
      }
      await this._loadAndPlay(this.queue[this.queueIndex], { step: -1 })
    },

    seek(time) {
      if (this._audio && this.currentTrack && Number.isFinite(time)) {
        const offset = Math.max(0, Math.min(time, this.duration || Infinity))
        this._transitions?.reset()
        this._audio.currentTime = offset
        this.currentTime = offset
        // The slider commits on release. Also save explicit jumps (including
        // lyric lines) when the previous periodic heartbeat was seconds ago.
        if (offset > 0 && offset < this.duration) this._flushProgress(this._audio.paused ? 'pause' : 'seek')
      }
    },

    seekPercent(percent) {
      if (this._audio && this.duration > 0) {
        this.seek(percent * this.duration)
      }
    },

    toggleMute() {
      if (this.volume > 0) this.audibleVolume = this.volume
      this.setVolume(this.volume ? 0 : this.audibleVolume)
    },

    setVolume(vol, persist = true) {
      this.volume = Math.max(0, Math.min(1, vol))
      if (this._audio) this._audio.volume = playbackVolume(this)
      this._transitions?.adjustVolume()
      if (persist) LocalStorage.set('audio-player-volume', this.volume)
    },

    toggleRepeat() {
      const modes = ['off', 'all', 'one']
      const idx = modes.indexOf(this.repeat)
      this.setRepeat(modes[(idx + 1) % modes.length])
    },

    setRepeat(mode) {
      if (!['off', 'all', 'one'].includes(mode)) return
      this._transitions?.invalidate()
      this.repeat = mode
      LocalStorage.set('audio-player-repeat', this.repeat)
    },

    toggleShuffle() {
      this._transitions?.invalidate()
      this.shuffle = !this.shuffle
      this._resetShuffle()
      LocalStorage.set('audio-player-shuffle', this.shuffle)
    },

    clearQueue() {
      this._transitions?.reset()
      this._cancelRadio()
      this.radioSeed = null
      this.queue = []
      this.queueIndex = -1
      this._shuffleHistory = []
      this._upcoming = []
    },

    close({ report = true } = {}) {
      this._recovery?.cancel()
      this.setSleepTimer(0)
      if (report) this._flushProgress('stop')
      this.currentTrack = this.requestedTrack = null
      this._loadId++
      unloadAudio(this._audio)
      this.isLoading = false
      this.isPlaying = false
      this.isVisible = false
      this.currentTime = 0
      this.duration = 0
      this.error = null
      this.statusMessage = null
      this.lyrics = null
      this.lyricsStatus = 'idle'
      this.clearQueue()
    },

    // The lyrics sheet is the only consumer. Reopening it should not refetch
    // the same song, including instrumentals that have no lyrics.
    async loadLyrics({ refresh = false } = {}) {
      const track = this.currentTrack
      if (!track?.guid || track.bookGuid || this.lyricsStatus === 'loading') return
      if (!refresh && ['ready', 'absent'].includes(this.lyricsStatus)) return
      const loadId = this._loadId
      this.lyricsStatus = 'loading'
      try {
        const response = await api.get(`/api/media/${track.guid}/lyrics`)
        if (loadId !== this._loadId) return
        this.lyrics = response.data
        this.lyricsStatus = 'ready'
      } catch (error) {
        if (loadId !== this._loadId) return
        this.lyrics = null
        this.lyricsStatus = error.response?.status === 404 ? 'absent' : 'error'
      }
    },

    _beginListen() {
      this._lastProgressReport = this._reportedSecond = null
      this._playbackId = this.currentTrack?.bookGuid ? null : crypto.randomUUID()
      this._fromStart = this.currentTime === 0
    },

    _acceptPreparedTrack(index, audio) {
      void this._reportProgress(true)
      this._loadId++
      this._recovery?.cancel()
      this._cancelRadio()
      this._selectSlot(index)
      this.queueStep = 1
      this.currentTrack = this.queue[index]
      this._audio = audio
      bindAudio(this, audio)
      this.lyrics = null
      this.lyricsStatus = 'idle'
      this.isLoading = audio.paused
      this.isPlaying = !audio.paused
      this.currentTime = audio.currentTime || 0
      this.duration = Number.isFinite(audio.duration) ? audio.duration : this.currentTrack.duration || 0
      this._beginListen()
      this._fromStart = true
    },

    _onTrackEnded() {
      if (this._transitions?.advance()) return
      // Report completion before moving on
      this._reportProgress(true)
      if (this.requestedTrack) {
        this.isPlaying = false
        return
      }

      if (this.repeat === 'one' && !this.currentTrack?.bookGuid) {
        this.seek(0)
        this._beginListen()
        void this.resume()
        return
      }
      const pending = this._extendRadio()
      if (pending) {
        // Pinia wraps action promises. The controller identifies the original request.
        const radio = this._radio
        void pending.then(() => {
          if (this._radio === radio && this._audio?.ended) void this.next()
        })
      } else {
        void this.next()
      }
    },

    /**
     * Report playback progress to viewing history (throttled to every 30s)
     */
    _maybeReportProgress() {
      const now = Date.now()
      if (!this._lastProgressReport || now - this._lastProgressReport > 30_000) {
        this._flushProgress()
      }
    },

    _flushProgress(event = 'progress') {
      if (!this.currentTrack || this._audio?.ended) return
      const seconds = Math.floor(this.currentTime)
      if (seconds === this._reportedSecond || (seconds < 1 && !this.currentTrack.bookGuid)) return
      void this._reportProgress(false, event)
    },

    /**
     * Send progress update to backend
     */
    async _reportProgress(completed, event = 'progress') {
      if (!this.currentTrack?.guid) return
      const dur = this._audio?.duration
      if (!dur || !isFinite(dur)) return
      const load = this._loadId
      const playbackId = this._playbackId
      const second = Math.floor(this.currentTime)
      this._lastProgressReport = Date.now()
      this._reportedSecond = second

      try {
        const sample = {
          event_name: completed ? 'finish' : event,
          progress_seconds: Math.floor(completed ? dur : this.currentTime),
          telemetry: audioSample(this.currentTrack),
        }
        if (this.currentTrack.bookGuid) {
          const index = this.queue.findIndex(track => track.guid === this.currentTrack.guid)
          if (index < 0) return
          const next = completed && index + 1 < this.queue.length
          const seconds = Math.floor(next ? 0 : this.currentTime)
          const track = next ? this.queue[index + 1] : this.currentTrack
          await saveViewingHistory({
            ...sample,
            content_type: 'book', content_guid: track.bookGuid,
            progress_percentage: 100 * (index + (completed ? 1 : this.currentTime / dur)) / this.queue.length,
            extra_data: JSON.stringify({ cfi: 'audio:' + track.guid + ':' + seconds }),
          })
          return
        }
        await saveViewingHistory({
          content_type: 'music',
          song_guid: this.currentTrack.guid,
          playback_id: this._playbackId,
          from_start: this._fromStart,
          ...sample,
          duration_seconds: Math.floor(dur),
        })
      } catch (err) {
        if (this._loadId === load && this._playbackId === playbackId && this._reportedSecond === second) {
          this._reportedSecond = null
        }
        logger.debug('Failed to report playback progress:', err)
      }
    },

    removeFromQueue(index) {
      if (!Number.isInteger(index) || index < 0 || index >= this.queue.length || this.currentTrack?.bookGuid) return
      this._transitions?.invalidate()
      this.queue.splice(index, 1)
      const adjust = (values) => values.filter((i) => i !== index).map((i) => i > index ? i - 1 : i)
      this._shuffleHistory = adjust(this._shuffleHistory)
      this._upcoming = adjust(this._upcoming)
      if (index < this.queueIndex) {
        this.queueIndex--
      } else if (index === this.queueIndex) {
        // Currently playing track was removed
        if (this.queue.length === 0) {
          this.close()
        } else {
          this.queueIndex = this._upcoming.shift() ?? this._shuffleHistory.pop() ??
            Math.min(this.queueIndex, this.queue.length - 1)
          this._loadAndPlay(this.queue[this.queueIndex])
        }
      }
    },
  },
})
