<template>
  <div class="exit-layer" @click.self="$emit('close')">
    <CouchControllerInvite
      v-if="dialog === 'phone'"
      :target="{ session_id: sessionId }"
      :count="localPads"
      @close="$emit('close')"
    />
    <section
      v-else-if="dialog === 'party'"
      class="exit-card"
      role="dialog"
      aria-modal="true"
      aria-labelledby="party-title"
    >
      <div class="row no-wrap items-center justify-between">
        <h2 id="party-title">{{ $t('party.gameGroup') }}</h2>
        <q-btn
          flat
          round
          dense
          class="cancel-exit"
          icon="mdi-close"
          :aria-label="$t('common.close')"
          @click="$emit('close')"
        />
      </div>
      <q-list dark>
        <PartyDetails
          in-game
          :controller="partyController"
          @left="$emit(guest ? 'detached' : 'close')"
        />
      </q-list>
    </section>
    <section
      v-else-if="dialog === 'devices'"
      class="exit-card"
      role="dialog"
      aria-modal="true"
      aria-labelledby="devices-title"
    >
      <h2 id="devices-title">{{ $t('playPage.gameDevices') }}</h2>
      <div v-for="client in devices" :key="client.id" class="row items-center q-gutter-sm q-mb-sm">
        <q-icon :name="deviceIcons[client.kind]" size="22px" />
        <span class="col">
          {{ deviceNames[client.kind] }}
          <small v-if="client.id === playerId">({{ $t('playPage.localDevice') }})</small>
        </span>
        <q-icon v-if="client.id === deviceState.owner" name="mdi-volume-high" size="20px" />
        <q-btn
          v-if="client.id !== playerId"
          flat
          no-caps
          color="red-3"
          :disable="deviceBusy || client.disconnect"
          :label="$t('playPage.gameDisconnect')"
          @click="deviceCommand('disconnect', client.id)"
        />
      </div>
      <p v-if="deviceError" role="alert">{{ $t('playPage.exitGameFailed') }}</p>
      <div class="row justify-end q-gutter-sm">
        <q-btn
          flat
          no-caps
          class="cancel-exit"
          :label="$t('playPage.cancel')"
          @click="$emit('close')"
        />
        <q-btn
          v-if="!listening"
          unelevated
          no-caps
          color="primary"
          :disable="deviceBusy"
          :label="$t('playPage.listenHere')"
          @click="deviceCommand('listen')"
        />
      </div>
    </section>
    <section
      v-else-if="dialog === 'twitch'"
      role="dialog"
      aria-modal="true"
      aria-labelledby="twitch-title"
      class="exit-card"
    >
      <h2 id="twitch-title">
        {{ $t(relay ? 'twitch.relayPrompt' : 'twitch.prompt') }}
      </h2>
      <p>{{ $t(relay ? 'twitch.relayInfo' : 'twitch.publicHint') }}</p>
      <div class="row justify-end q-gutter-sm">
        <q-btn
          flat
          no-caps
          class="cancel-exit"
          :label="$t('twitch.skip')"
          @click="$emit('close')"
        />
        <q-btn
          unelevated
          no-caps
          color="deep-purple-7"
          icon="mdi-broadcast"
          class="go-live"
          :label="$t(relay ? 'twitch.relayStart' : 'twitch.broadcast')"
          @click="$emit('broadcast')"
        />
      </div>
    </section>
    <section
      v-else-if="dialog === 'leaveTwitch'"
      role="dialog"
      aria-modal="true"
      aria-labelledby="leave-title"
      class="exit-card"
    >
      <h2 id="leave-title">
        {{ broadcastText('twitch.leavePrompt') }}
      </h2>
      <p>{{ $t(relay ? 'twitch.relayLeave' : 'twitch.leaveHint') }}</p>
      <p v-if="exitFailed" class="text-red-3" role="alert">
        {{ broadcastText('twitch.stopError') }}
      </p>
      <div class="row justify-end q-gutter-sm">
        <q-btn
          flat
          no-caps
          class="cancel-exit"
          :label="$t('playPage.cancel')"
          :disable="!!exiting"
          @click="$emit('close')"
        />
        <q-btn
          flat
          no-caps
          class="stop-twitch"
          :label="broadcastText('twitch.stopOnly')"
          :disable="!!exiting"
          @click="$emit('exit', 'keep', 'stop')"
        />
        <q-btn
          unelevated
          no-caps
          color="deep-purple-7"
          class="keep-twitch"
          :label="$t('twitch.keep')"
          :disable="!!exiting"
          @click="$emit('exit', 'keep', 'keep')"
        />
      </div>
    </section>
    <section v-else role="dialog" aria-modal="true" aria-labelledby="exit-title" class="exit-card">
      <h2 id="exit-title">{{ $t('playPage.exitGame') }}</h2>
      <p>
        {{
          $t(
            guest
              ? 'party.leaveGameHint'
              : interrupted
                ? 'playPage.leaveOfflineHint'
                : 'playPage.exitGameHint',
          )
        }}
      </p>
      <p v-if="exitFailed" class="text-red-3" role="alert">{{ $t('playPage.exitGameFailed') }}</p>
      <div class="row justify-end q-gutter-sm">
        <q-btn
          flat
          no-caps
          class="cancel-exit"
          :label="$t('playPage.cancel')"
          :disable="!!exiting"
          @click="$emit('close')"
        />
        <q-btn
          flat
          no-caps
          v-if="!guest"
          class="end-game text-red-3"
          :label="$t('playPage.endGame')"
          :loading="exiting === 'end'"
          :disable="!!exiting"
          @click="$emit('exit', 'end')"
        />
        <q-btn
          unelevated
          no-caps
          color="primary"
          class="keep-game"
          :label="
            $t(
              guest
                ? 'party.leaveGame'
                : interrupted
                  ? 'playPage.leaveOffline'
                  : 'playPage.keepGame',
            )
          "
          :loading="exiting === 'keep'"
          :disable="!!exiting"
          @click="$emit('exit', 'keep')"
        />
      </div>
    </section>
  </div>
</template>

<script setup>
import { useI18n } from 'vue-i18n'
import CouchControllerInvite from 'src/features/gaming/couch-play/CouchControllerInvite.vue'
import PartyDetails from 'src/features/parties/PartyDetails.vue'

const props = defineProps({
  dialog: { type: String, required: true },
  sessionId: { type: String, required: true },
  playerId: { type: String, required: true },
  context: { type: Object, required: true },
  partyController: Number,
  localPads: Number,
  guest: Boolean,
  relay: Boolean,
  interrupted: Boolean,
  exiting: String,
  exitFailed: Boolean,
})
defineEmits(['close', 'detached', 'broadcast', 'exit'])
const { t } = useI18n()
const { deviceState, devices, listening, deviceBusy, deviceError, deviceCommand } = props.context
const deviceNames = { desktop: 'Desktop', android: 'Android', browser: 'Browser' }
const deviceIcons = { desktop: 'mdi-monitor', android: 'mdi-cellphone', browser: 'mdi-web' }

function broadcastText(key) {
  const title = t(key)
  return props.relay ? title.replaceAll('Twitch', 'ContentCreatorr') : title
}
</script>

<style lang="scss" scoped>
.exit-layer {
  position: absolute;
  inset: 0;
  display: grid;
  place-items: center;
  background: #02071199;
  z-index: 60;
}
.exit-card {
  width: min(480px, 94vw);
  max-height: 92dvh;
  overflow: auto;
  padding: 20px;
  color: white;
  background: var(--game-panel, #101a29);
  border: 1px solid #ffffff26;
  border-radius: 20px;
  box-shadow: 0 12px 40px #0006;
  h2 {
    margin: 0 0 8px;
    font-size: 20px;
    font-weight: 600;
    line-height: 1.3;
  }
  p {
    color: #c8d4e5;
  }
}
</style>
