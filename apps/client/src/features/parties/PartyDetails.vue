<template>
  <q-item-label header>{{ $t('party.activeParty') }}</q-item-label>

  <q-item v-if="partyStore.activeParty?.media_type !== 'game'">
    <q-item-section avatar>
      <q-icon name="mdi-account-group" color="primary" />
    </q-item-section>
    <q-item-section>
      <q-item-label>{{
        partyStore.activeParty?.name || partyStore.activeParty?.media_title || $t('party.unnamed')
      }}</q-item-label>
      <q-item-label caption>
        {{ $t('party.members') }}: {{ partyStore.connectedMembers.length }}
      </q-item-label>
    </q-item-section>
  </q-item>

  <q-item v-if="partyStore.activeParty?.media_type === 'game'">
    <q-item-section avatar><q-icon name="mdi-controller" /></q-item-section>
    <q-item-section>
      <q-item-label v-if="partyStore.activeParty?.name" caption>{{
        partyStore.activeParty.name
      }}</q-item-label>
      <q-item-label>{{ partyStore.activeParty?.media_title }}</q-item-label>
      <q-item-label caption>
        {{
          controller
            ? t('party.controller', { n: controller })
            : t(partyStore.activeParty?.game_session_id ? 'party.spectator' : 'party.waitGame')
        }}
      </q-item-label>
    </q-item-section>
    <q-item-section side v-if="!inGame && partyStore.activeParty?.game_session_id">
      <q-btn
        unelevated
        no-caps
        color="primary"
        :label="t('party.playGame')"
        @click="emit('play')"
      />
    </q-item-section>
  </q-item>
  <q-item v-if="inGame">
    <q-item-section>
      <q-item-label>{{
        $t(partyStore.activeParty?.game_mode === 'single' ? 'party.onePad' : 'party.manyPads')
      }}</q-item-label>
      <q-item-label
        v-if="
          partyStore.activeParty?.game_mode === 'multi' &&
          partyStore.activeParty?.controllers_available != null
        "
        caption
      >
        {{ $t('party.freePads', { n: partyStore.activeParty.controllers_available }) }}
      </q-item-label>
    </q-item-section>
    <q-item-section side><PartyControllerButton /></q-item-section>
  </q-item>
  <!-- Party Code -->
  <q-item>
    <q-item-section avatar>
      <q-icon name="mdi-tag" color="grey" />
    </q-item-section>
    <q-item-section>
      <q-item-label caption>{{ $t('party.partyCode') }}</q-item-label>
      <q-item-label class="text-weight-bold text-h6">
        {{ partyStore.partyCode }}
      </q-item-label>
    </q-item-section>
    <q-item-section side>
      <q-btn
        flat
        dense
        round
        :aria-label="$t('party.copyCode')"
        icon="mdi-content-copy"
        size="sm"
        @click.stop="copyCode"
      >
        <q-tooltip>{{ $t('party.copyCode') }}</q-tooltip>
      </q-btn>
    </q-item-section>
  </q-item>

  <q-separator />

  <!-- Member List -->
  <q-item-label header
    >{{ $t('party.members') }} ({{ partyStore.connectedMembers.length }})</q-item-label
  >

  <q-item v-for="member in partyStore.connectedMembers" :key="member.guid" dense>
    <q-item-section avatar>
      <q-avatar :color="member.is_connected ? 'primary' : 'grey'" text-color="white" size="28px">
        <q-icon name="mdi-account" size="16px" />
      </q-avatar>
    </q-item-section>
    <q-item-section>
      <q-item-label>
        {{ member.username }}
        <q-badge v-if="member.is_host" color="primary" class="q-ml-xs">{{
          $t('party.host')
        }}</q-badge>
      </q-item-label>
      <q-item-label v-if="member.controller" caption class="text-positive">
        <q-icon name="mdi-controller" class="q-mr-xs" />
        {{ t('party.controller', { n: member.controller }) }}
      </q-item-label>
      <q-item-label v-else-if="member.watching" caption>{{ t('party.spectator') }}</q-item-label>
      <q-item-label v-else caption :class="member.is_connected ? 'text-positive' : 'text-negative'">
        {{ member.is_connected ? $t('party.connected') : $t('party.disconnected') }}
      </q-item-label>
    </q-item-section>
    <PartyControllerButton v-if="inGame && member.watching" :recipient="member" compact />
    <q-item-section side v-if="partyStore.isHost && !member.is_host">
      <q-btn
        flat
        dense
        round
        icon="mdi-account-remove"
        color="negative"
        size="sm"
        @click.stop="kickMember(member)"
      >
        <q-tooltip>{{ $t('party.kickMember') }}</q-tooltip>
      </q-btn>
    </q-item-section>
  </q-item>

  <q-separator />

  <q-item clickable v-close-popup @click="leaveWatchParty">
    <q-item-section avatar>
      <q-icon name="mdi-exit-to-app" color="negative" />
    </q-item-section>
    <q-item-section>
      <q-item-label>{{
        $t(partyStore.isHost ? 'party.endParty' : 'party.leaveParty')
      }}</q-item-label>
    </q-item-section>
  </q-item>
</template>
<script setup>
import { onMounted } from 'vue'
import PartyControllerButton from './PartyControllerButton.vue'
import { useQuasar } from 'quasar'
import { useClipboard } from 'src/shared/composables/useClipboard'
import { usePartyStore } from 'src/features/parties/party'
import { useI18n } from 'vue-i18n'
import { logger } from 'src/shared/utils/logger'

const props = defineProps({ inGame: Boolean, controller: { type: Number, default: 0 } })
const emit = defineEmits(['play', 'left'])
const $q = useQuasar()
const { copy } = useClipboard()
const { t } = useI18n()
const partyStore = usePartyStore()
onMounted(() => {
  if (props.inGame) void partyStore.fetchPartyDetails()
})
function copyCode() {
  const code = partyStore.partyCode
  if (!code) return
  copy(code, {
    successMessage: t('party.codeCopied'),
    errorMessage: t('party.copyError'),
  })
}

async function kickMember(member) {
  $q.dialog({
    title: t('party.kickMember'),
    message: t('party.confirmKick', { name: member.username }),
    cancel: t('party.cancel'),
    ok: { label: t('party.kick'), color: 'negative' },
  }).onOk(async () => {
    await partyStore.kickMember(member.user_id)
  })
}

async function leaveWatchParty() {
  try {
    await partyStore.leaveParty()
    emit('left')
  } catch (error) {
    logger.error('Failed to leave party:', error)
  }
}
</script>
