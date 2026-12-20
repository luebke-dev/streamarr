<template>
  <q-btn flat dense round icon="mdi-account-multiple" :aria-label="$t('watchParty.title')">
    <q-badge v-if="partyStore.isInParty" color="primary" floating>
      {{ partyStore.members.length }}
    </q-badge>

    <q-menu @before-show="onMenuOpen">
      <q-list style="min-width: 300px">
        <!-- If in a party, show party info -->
        <PartyDetails v-if="partyStore.isInParty" />

        <!-- If not in a party, show create/join options -->
        <template v-else>
          <q-item-label header>{{ $t('watchParty.title') }}</q-item-label>

          <q-item clickable v-close-popup @click="openPartyDialog('create')">
            <q-item-section avatar>
              <q-icon name="mdi-plus-circle" color="primary" />
            </q-item-section>
            <q-item-section>
              <q-item-label>{{ $t('watchParty.create') }}</q-item-label>
              <q-item-label caption>{{ $t('watchParty.createPartyHint') }}</q-item-label>
            </q-item-section>
          </q-item>

          <q-item clickable v-close-popup @click="openPartyDialog('join')">
            <q-item-section avatar>
              <q-icon name="mdi-login" color="primary" />
            </q-item-section>
            <q-item-section>
              <q-item-label>{{ $t('watchParty.join') }}</q-item-label>
              <q-item-label caption>{{ $t('watchParty.joinPartyHint') }}</q-item-label>
            </q-item-section>
          </q-item>

          <!-- Friends' active parties -->
          <template v-if="friendsParties.length > 0">
            <q-separator />
            <q-item-label header>{{ $t('watchParty.friendsParties') }}</q-item-label>

            <q-item
              v-for="party in friendsParties"
              :key="party.guid"
              clickable
              v-close-popup
              @click="joinFriendsParty(party.party_code)"
            >
              <q-item-section avatar>
                <q-icon name="mdi-account-group" color="accent" />
              </q-item-section>
              <q-item-section>
                <q-item-label>{{ party.name || $t('watchParty.unnamed') }}</q-item-label>
                <q-item-label caption>
                  {{ party.owner_name }} · {{ $t('watchParty.members') }}: {{ party.member_count }}
                </q-item-label>
              </q-item-section>
              <q-item-section side>
                <q-btn flat dense round icon="mdi-login" color="primary" size="sm">
                  <q-tooltip>{{ $t('watchParty.join') }}</q-tooltip>
                </q-btn>
              </q-item-section>
            </q-item>
          </template>
        </template>
      </q-list>
    </q-menu>
  </q-btn>
</template>

<script setup>
import { ref, defineAsyncComponent } from 'vue'
import { useQuasar } from 'quasar'
import PartyDetails from './PartyDetails.vue'
import { usePartyStore } from 'stores/party'
import { useRouter } from 'vue-router'
import { logger } from 'src/utils/logger'

const PartyDialog = defineAsyncComponent(() => import('components/PartyDialog.vue'))

const $q = useQuasar()
const router = useRouter()
const partyStore = usePartyStore()

const friendsParties = ref([])

async function onMenuOpen() {
  if (!partyStore.isInParty) {
    friendsParties.value = await partyStore.fetchFriendsParties()
  } else {
    await partyStore.fetchPartyDetails()
  }
}

async function joinFriendsParty(partyCode) {
  try {
    const partyData = await partyStore.joinParty(partyCode)

    // Navigate to PlayPage if the party has active media
    if (partyData?.media_id) {
      router.push({
        name: 'play',
        params: { id: partyData.media_id },
        query: { type: partyData.media_type || 'movie' },
      })
    }
  } catch (error) {
    logger.error('Failed to join friends party:', error)
  }
}

function openPartyDialog(initialTab = 'create') {
  $q.dialog({
    component: PartyDialog,
    componentProps: {
      initialTab,
    },
  })
}
</script>
