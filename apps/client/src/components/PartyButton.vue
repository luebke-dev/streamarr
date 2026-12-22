<template>
  <q-btn
    flat
    dense
    round
    icon="mdi-account-multiple"
    :aria-label="$t('watchParty.title')"
    @click="open"
  >
    <q-badge v-if="partyStore.isInParty" color="primary" floating>
      {{ partyStore.connectedMembers.length }}
    </q-badge>
    <q-tooltip>{{ $t('watchParty.title') }}</q-tooltip>
  </q-btn>
</template>

<script setup>
import { useQuasar } from 'quasar'
import { useRoute } from 'vue-router'
import { usePartyStore } from 'stores/party'
import PartyDialog from './PartyDialog.vue'

const $q = useQuasar()
const route = useRoute()
const partyStore = usePartyStore()

function open() {
  const playing = route.name === 'play'
  $q.dialog({
    component: PartyDialog,
    componentProps: playing
      ? { mediaId: route.params.id, mediaType: route.query.type || 'movie' }
      : {},
  })
}
</script>
