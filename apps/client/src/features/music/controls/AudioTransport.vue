<template>
  <div class="transport" :class="{ compact, book }">
    <q-btn
      v-if="book"
      flat
      round
      class="mode"
      icon="mdi-tune"
      :aria-label="$t('audioPlayer.bookOptions')"
    >
      <q-menu>
        <q-list dark>
          <q-item-label header>{{ $t('audioPlayer.bookSpeed') }}</q-item-label>
          <q-item
            v-for="speed in [0.75, 1, 1.25, 1.5, 1.75, 2]"
            :key="speed"
            clickable
            v-close-popup
            :active="player.bookSpeed === speed"
            @click="player.setBookSpeed(speed)"
          >
            <q-item-section>{{ speed }}×</q-item-section>
          </q-item>
          <q-item-label header>{{ $t('audioPlayer.bookSleep') }}</q-item-label>
          <q-item
            v-for="minutes in [0, 15, 30, 45, 60]"
            :key="'timer' + minutes"
            clickable
            v-close-popup
            :active="player.sleepMinutes === minutes"
            @click="player.setSleepTimer(minutes)"
          >
            <q-item-section>{{
              minutes ? minutes + ' min' : $t('audioPlayer.timerOff')
            }}</q-item-section>
          </q-item>
        </q-list>
      </q-menu>
    </q-btn>
    <q-btn
      v-else-if="!player.remote"
      flat
      round
      class="mode"
      icon="mdi-shuffle-variant"
      :class="{ selected: player.shuffle }"
      :aria-pressed="player.shuffle"
      :aria-label="$t('audioPlayer.shuffle')"
      @click="player.toggleShuffle()"
    />
    <q-btn
      v-if="player.remote && player.canRewind"
      flat
      round
      class="mode"
      icon="mdi-rewind-10"
      :aria-label="$t('remoteControl.skipBackward')"
      @click="player.rewind()"
    />
    <q-btn
      flat
      round
      class="skip"
      icon="mdi-skip-previous"
      :disable="!player.hasPrevious"
      :aria-label="$t('audioPlayer.previous')"
      @click="player.previous()"
    />
    <q-btn
      round
      unelevated
      class="play"
      :flat="compact && narrow"
      :icon="
        player.error && !player.isPlaying
          ? 'mdi-refresh'
          : player.isPlaying
            ? 'mdi-pause'
            : 'mdi-play'
      "
      :aria-label="
        $t(
          player.error && !player.isPlaying
            ? 'audioPlayer.retry'
            : player.isPlaying
              ? 'common.pause'
              : 'common.play',
        )
      "
      :loading="player.isLoading && !player.isPlaying"
      :disable="player.canPlay === false"
      @click="player.togglePlay()"
    />
    <q-btn
      flat
      round
      class="skip"
      icon="mdi-skip-next"
      :disable="!player.hasNext"
      :aria-label="$t('audioPlayer.next')"
      @click="player.next()"
    />
    <q-btn
      v-if="player.remote && player.canForward"
      flat
      round
      class="mode"
      icon="mdi-fast-forward-10"
      :aria-label="$t('remoteControl.skipForward')"
      @click="player.forward()"
    />
    <q-btn
      v-if="!book && !player.remote"
      flat
      round
      class="mode"
      :icon="player.repeat === 'one' ? 'mdi-repeat-once' : 'mdi-repeat'"
      :class="{ selected: player.repeat !== 'off' }"
      :aria-pressed="player.repeat !== 'off'"
      :aria-label="$t(player.repeat === 'one' ? 'audioPlayer.repeatOne' : 'audioPlayer.repeat')"
      @click="player.toggleRepeat()"
    />
  </div>
</template>

<script setup>
import { computed } from 'vue'
import { useQuasar } from 'quasar'

const props = defineProps({ compact: Boolean, player: { type: Object, required: true } })
const $q = useQuasar()
const narrow = computed(() => $q.screen.width < 700)
const book = computed(() => !!(props.player.currentTrack || props.player.requestedTrack)?.bookGuid)
</script>

<style lang="scss" scoped>
.transport {
  color: #fff;
  display: flex;
  align-items: center;
  justify-content: space-between;
  &.book {
    justify-content: space-evenly;
  }
}
.mode {
  color: #c3cdd9;
}
.selected {
  color: #67d7ff;
}
.selected::after {
  content: '';
  position: absolute;
  bottom: 1px;
  width: 4px;
  height: 4px;
  border-radius: 50%;
  background: currentColor;
}
.play {
  color: #0a111c;
  background: white;
  font-size: clamp(20px, 5.2vw, 24px);
}
.skip {
  font-size: clamp(15px, 4.5vw, 19px);
}
.compact {
  gap: 5px;
  .play,
  .skip {
    font-size: 15px;
  }
  .mode {
    font-size: 13px;
  }
}
@media (max-width: 899px) {
  .compact .mode {
    display: none;
  }
}
@media (max-width: 699px) {
  .compact {
    .skip {
      display: none;
    }
    .play {
      color: white;
      background: transparent;
    }
  }
}
</style>
