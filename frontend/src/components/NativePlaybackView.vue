<template>
  <div
    class="native-playback"
    data-test="native-playback"
    :class="{ 'controls-hidden': !controlsVisible }"
    @mousemove="showControls"
    @touchstart="showControls"
    @focusin="showControls"
    @focusout="showControls"
    @click="showControls"
  >
    <div class="native-playback__inner">
      <h2 class="native-playback__title">{{ title }}</h2>

      <p
        v-for="(notice, index) in notices"
        :key="index"
        class="native-playback__notice"
        data-test="notice"
      >
        {{ $t(`playPage.nativePlayback.notice.${notice.kind}`, noticeParams(notice)) }}
      </p>

      <p class="native-playback__hint">
        {{ hint || $t('playPage.nativePlayback.hint') }}
      </p>

      <!--
        The transport controls. They live here rather than in the web player's bar because there
        is no media element to attach to: every action is a command to the shell, which owns the
        player. Seeking is relative on purpose — the panel shows no precise position, so an
        absolute jump would ask the user to guess a number.
      -->
      <div class="native-playback__transport" data-test="native-transport">
        <q-btn
          flat
          dense
          icon="mdi-rewind-10"
          data-test="native-back-10"
          @click="$emit('seek', -10)"
        />
        <q-btn
          flat
          dense
          :icon="isPaused ? 'mdi-play' : 'mdi-pause'"
          data-test="native-toggle-pause"
          @click="$emit('toggle-pause')"
        />
        <q-btn
          flat
          dense
          icon="mdi-fast-forward-10"
          data-test="native-forward-10"
          @click="$emit('seek', 10)"
        />
        <q-btn
          flat
          dense
          icon="mdi-fullscreen"
          data-test="native-fullscreen"
          @click="$emit('toggle-fullscreen')"
        />
      </div>

      <div class="native-playback__actions">
        <q-btn color="primary" :label="$t('common.close')" no-caps @click="$emit('close')" />
        <q-btn
          v-if="isResuming"
          outline
          color="primary"
          :label="$t('playPage.nativePlayback.restart')"
          no-caps
          @click="$emit('restart')"
        />
      </div>

      <!--
        Audio and subtitle selection.

        mpv decodes, so the language list comes from mpv's own tracks — not from
        the file's `textTracks`, which the browser would describe for a stream the
        player never received. Each dropdown is disabled when there is nothing to
        choose, rather than hidden: a user looking for the control should find it
        and see that there is only one option.
      -->
      <div
        v-if="tracks"
        class="native-playback__tracks"
        @focusin="selectingTrack = true"
        @focusout="selectingTrack = false"
        data-test="native-tracks"
      >
        <div class="native-playback__track">
          <label for="native-audio-track">{{ $t('playPage.nativePlayback.audioTrack') }}</label>
          <select
            id="native-audio-track"
            :value="tracks.selectedAudio ?? ''"
            data-test="native-audio-select"
            @change="
              $emit('select-audio', $event.target.value === '' ? null : Number($event.target.value))
            "
          >
            <option v-for="track in tracks.audio" :key="track.id" :value="track.id">
              {{ track.label
              }}<template v-if="track.external">
                · {{ $t('playPage.nativePlayback.external') }}</template
              >
            </option>
          </select>
        </div>

        <div class="native-playback__track">
          <label for="native-subtitle-track">{{
            $t('playPage.nativePlayback.subtitleTrack')
          }}</label>
          <select
            id="native-subtitle-track"
            :value="tracks.selectedSubtitle ?? ''"
            data-test="native-subtitle-select"
            @change="
              $emit(
                'select-subtitle',
                $event.target.value === '' ? null : Number($event.target.value),
              )
            "
          >
            <!--
              An explicit "off" entry. mpv spells it `no`, and passing `auto`
              instead would let mpv re-select the subtitle the user just turned
              off — the distinction the composable already makes.
            -->
            <option value="">{{ $t('playPage.nativePlayback.subtitlesOff') }}</option>
            <option v-for="track in tracks.subtitles" :key="track.id" :value="track.id">
              {{ track.label
              }}<template v-if="track.external">
                · {{ $t('playPage.nativePlayback.external') }}</template
              >
            </option>
          </select>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue'
import { useControlsAutoHide } from 'src/composables/useControlsAutoHide'

/**
 * What the player has to say, as structured facts.
 *
 * The core crate produces these as typed variants rather than sentences, because the
 * default language here is `en-US` and a sentence assembled in Rust could not be
 * translated afterwards — the position of a number differs between languages. Each
 * variant carries a `kind`, which is its translation key, plus whatever data the message
 * needs.
 */
const props = defineProps({
  title: { type: String, default: '' },
  /**
   * Shell-specific replacement for the hint line.
   *
   * The default hint describes mpv's own window and its keyboard shortcuts (F, Space). Both
   * are false on a phone, so Android passes its own sentence instead of leaving a true
   * statement about the desktop on an Android screen. Empty means "use the default".
   */
  hint: { type: String, default: '' },
  notices: { type: Array, default: () => [] },
  isResuming: { type: Boolean, default: false },
  /// Whether the shell currently reports a pause, so the button can show the other action.
  isPaused: { type: Boolean, default: false },
  /**
   * The track list from mpv, or `null` before one has arrived.
   *
   * `null` rather than an empty list: "not read yet" and "this file has no
   * subtitle tracks" are different, and the panel must not claim the second while
   * the first is true.
   */
  tracks: { type: Object, default: null },
})

const selectingTrack = ref(false)
const { controlsVisible, showControls } = useControlsAutoHide({
  isPlayingRef: computed(() => !props.isPaused),
  isDraggingRef: selectingTrack,
})
onMounted(showControls)

defineEmits([
  'close',
  'restart',
  'select-audio',
  'select-subtitle',
  'toggle-pause',
  'seek',
  'toggle-fullscreen',
])

/** The interpolation values for one notice, formatted for the current locale. */
function noticeParams(notice) {
  if (notice?.kind !== 'resuming') return {}
  // Formatted here rather than in Rust: a duration is written differently in different
  // locales, and `toLocaleTimeString` knows that.
  const total = Math.max(0, Math.round(notice.position_seconds || 0))
  const hours = Math.floor(total / 3600)
  const minutes = Math.floor((total % 3600) / 60)
  const seconds = total % 60
  const pad = (value) => String(value).padStart(2, '0')
  return {
    position: hours > 0 ? `${hours}:${pad(minutes)}:${pad(seconds)}` : `${minutes}:${pad(seconds)}`,
  }
}
</script>

<style scoped>
.native-playback {
  position: fixed;
  inset: 0;
  display: flex;
  align-items: flex-end;
  color: white;
}
.native-playback__inner {
  width: 100%;
  max-height: 100%;
  overflow: auto;
  display: flex;
  gap: 12px 24px;
  align-items: center;
  flex-wrap: wrap;
  padding: 64px var(--library-gutter) 24px;
  background: linear-gradient(transparent, #000d 50%);
  transition: opacity 0.2s;
}
.controls-hidden {
  cursor: none;
}
.controls-hidden .native-playback__inner {
  opacity: 0;
  pointer-events: none;
}
.native-playback__title {
  flex: 1 1 240px;
  font-size: 1.25rem;
  font-weight: 600;
  line-height: 1.3;
  margin: 0;
}
.native-playback__hint,
.native-playback__notice {
  order: -1;
  width: 100%;
  margin: 0;
  color: #ddd;
  font-size: 0.95rem;
  text-shadow: 0 1px 5px black;
}
.native-playback__tracks,
.native-playback__transport,
.native-playback__actions {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
}
.native-playback__transport :deep(.q-btn) {
  min-width: 44px;
  min-height: 44px;
  border-radius: 50%;
}
.native-playback__tracks {
  order: 1;
}
.native-playback__track {
  display: grid;
  gap: 4px;
}
.native-playback__track select {
  max-width: min(80vw, 260px);
  padding: 8px;
  border-radius: 6px;
  border: 1px solid #fff4;
  background: #171717;
  color: white;
}
</style>
