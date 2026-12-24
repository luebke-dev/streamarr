<template>
  <q-item-label header>{{ $t('watchParty.activeParty') }}</q-item-label>

  <q-item v-if="partyStore.activeParty?.media_type !== 'game'">
    <q-item-section avatar>
      <q-icon name="mdi-account-group" color="primary" />
    </q-item-section>
    <q-item-section>
      <q-item-label>{{
        partyStore.activeParty?.name ||
        partyStore.activeParty?.media_title ||
        $t('watchParty.unnamed')
      }}</q-item-label>
      <q-item-label caption>
        {{ $t('watchParty.members') }}: {{ partyStore.connectedMembers.length }}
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
            ? t('watchParty.controller', { n: controller })
            : t(
                partyStore.activeParty?.game_session_id
                  ? 'watchParty.controllerHint'
                  : 'watchParty.waitGame',
              )
        }}
      </q-item-label>
    </q-item-section>
    <q-item-section side v-if="!controller && partyStore.activeParty?.game_session_id">
      <q-btn
        unelevated
        no-caps
        color="primary"
        :label="t('watchParty.playGame')"
        @click="emit('play')"
      />
    </q-item-section>
  </q-item>
  <!-- Party Code -->
  <q-item>
    <q-item-section avatar>
      <q-icon name="mdi-tag" color="grey" />
    </q-item-section>
    <q-item-section>
      <q-item-label caption>{{ $t('watchParty.partyCode') }}</q-item-label>
      <q-item-label class="text-weight-bold text-h6">
        {{ partyStore.partyCode }}
      </q-item-label>
    </q-item-section>
    <q-item-section side>
      <q-btn
        flat
        dense
        round
        :aria-label="$t('watchParty.copyCode')"
        icon="mdi-content-copy"
        size="sm"
        @click.stop="copyCode"
      >
        <q-tooltip>{{ $t('watchParty.copyCode') }}</q-tooltip>
      </q-btn>
    </q-item-section>
  </q-item>

  <q-separator />

  <!-- Member List -->
  <q-item-label header
    >{{ $t('watchParty.members') }} ({{ partyStore.connectedMembers.length }})</q-item-label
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
          $t('watchParty.host')
        }}</q-badge>
      </q-item-label>
      <q-item-label v-if="member.controller" caption class="text-positive">
        <q-icon name="mdi-controller" class="q-mr-xs" />
        {{ t('watchParty.controller', { n: member.controller }) }}
      </q-item-label>
      <q-item-label v-else caption :class="member.is_connected ? 'text-positive' : 'text-negative'">
        {{ member.is_connected ? $t('watchParty.connected') : $t('watchParty.disconnected') }}
      </q-item-label>
    </q-item-section>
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
        <q-tooltip>{{ $t('watchParty.kickMember') }}</q-tooltip>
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
        $t(partyStore.isHost ? 'watchParty.endParty' : 'watchParty.leaveParty')
      }}</q-item-label>
    </q-item-section>
  </q-item>
</template>
<script setup>
import { onMounted, onBeforeUnmount } from 'vue'
import { useQuasar } from 'quasar'
import { useClipboard } from 'src/composables/useClipboard'
import { usePartyStore } from 'stores/party'
import { useI18n } from 'vue-i18n'
import { logger } from 'src/utils/logger'

const props = defineProps({ controller: { type: Number, default: 0 } })
const emit = defineEmits(['play', 'left'])
const $q = useQuasar()
const { copy } = useClipboard()
const { t } = useI18n()
const partyStore = usePartyStore()
onMounted(() => {
  partyStore.rosterVisible = true
  // PartyDialog already refreshes on open. The in-game sheet is mounted directly.
  if (props.controller) void partyStore.fetchPartyDetails()
})
onBeforeUnmount(() => {
  partyStore.rosterVisible = false
})
function copyCode() {
  const code = partyStore.partyCode
  if (!code) return
  copy(code, {
    successMessage: t('watchParty.codeCopied'),
    errorMessage: t('watchParty.copyError'),
  })
}

async function kickMember(member) {
  $q.dialog({
    title: t('watchParty.kickMember'),
    message: t('watchParty.confirmKick', { name: member.username }),
    cancel: t('watchParty.cancel'),
    ok: { label: t('watchParty.kick'), color: 'negative' },
  }).onOk(async () => {
    await partyStore.kickMember(member.user_id)
  })
}

async function leaveWatchParty() {
  try {
    await partyStore.leaveParty()
    emit('left')
  } catch (error) {
    logger.error('Failed to leave watch party:', error)
  }
}
</script>
