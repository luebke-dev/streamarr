<template>
  <q-btn flat dense round icon="mdi-account-multiple" :aria-label="$t('party.title')" @click="open">
    <q-badge v-if="partyStore.isInParty" color="primary" floating>
      {{ partyStore.connectedMembers.length }}
    </q-badge>
    <q-tooltip>{{ $t('party.title') }}</q-tooltip>
  </q-btn>
</template>

<script setup>
import { defineAsyncComponent } from 'vue'
import { useQuasar } from 'quasar'
import { useRoute } from 'vue-router'
import { usePartyStore } from 'src/features/parties/party'

const PartyDialog = defineAsyncComponent(() => import('./PartyDialog.vue'))
const props = defineProps({ games: Boolean })

const $q = useQuasar()
const route = useRoute()
const partyStore = usePartyStore()

function open() {
  const playing = route.name === 'play'
  $q.dialog({
    component: PartyDialog,
    componentProps: playing
      ? { mediaId: route.params.id, mediaType: route.query.type || 'movie', fromPlayer: true }
      : { games: props.games },
  })
}
</script>
