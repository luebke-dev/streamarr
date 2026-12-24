<template>
  <q-dialog ref="dialogRef" :position="fromPlayer ? 'right' : 'standard'" @hide="onDialogHide">
    <q-card
      class="party-dialog column no-wrap"
      :class="{ 'party-dialog--player': fromPlayer }"
      dark
    >
      <q-card-section class="row items-center no-wrap q-py-sm">
        <div class="col text-h6">{{ $t('party.title') }}</div>
        <q-btn
          flat
          round
          dense
          icon="mdi-close"
          :aria-label="$t('common.close')"
          @click="onDialogCancel"
        />
      </q-card-section>

      <q-list v-if="partyStore.isInParty" class="scroll">
        <PartyDetails @play="openGame" />
        <section v-if="canHost" class="q-pa-md">
          <PartyGamePicker v-model="game" />
          <PartyGameMode
            v-if="partyStore.isHost"
            :model-value="room.game_mode || 'single'"
            @update:model-value="setMode"
          />
          <p v-else class="text-caption text-grey-5">
            {{ t(room.game_mode === 'multi' ? 'party.multiHint' : 'party.singleHint') }}
          </p>
          <p class="text-caption text-grey-5 q-my-sm">{{ t('party.shareHint') }}</p>
          <div v-if="error" class="text-negative" role="alert">{{ error }}</div>
          <q-btn
            v-if="game"
            unelevated
            no-caps
            color="primary"
            icon="mdi-controller"
            :disable="busy"
            :label="t('party.hostGame')"
            @click="hostGame(game.guid)"
          />
        </section>
      </q-list>
      <template v-else>
        <q-tabs
          v-model="tab"
          dense
          no-caps
          align="justify"
          active-color="white"
          indicator-color="primary"
        >
          <q-tab name="join" :label="$t('party.groups')" />
          <q-tab name="create" :label="$t('party.create')" />
          <q-tab v-if="allowGames" name="couch" :label="t('party.couch.title')" />
        </q-tabs>
        <q-separator dark />
        <q-card-section class="scroll">
          <template v-if="tab === 'join'">
            <q-form class="row items-center no-wrap q-gutter-x-sm" @submit="joinWithCode">
              <q-input
                v-model="joinCode"
                class="col"
                outlined
                dense
                dark
                mask="XXXXXXXX"
                :label="$t('party.partyCode')"
                autocomplete="off"
                autocapitalize="characters"
                :disable="busy"
                @update:model-value="error = ''"
              >
                <template #prepend><q-icon name="mdi-key-outline" size="sm" /></template>
              </q-input>
              <q-btn
                no-caps
                unelevated
                type="submit"
                color="primary"
                :label="$t('party.join')"
                :disable="busy || !validCode"
                :loading="pending === 'code'"
              />
            </q-form>
            <div v-if="error" class="text-negative q-mt-sm" role="alert">{{ error }}</div>
            <div class="row items-center no-wrap q-mt-md">
              <div class="col text-subtitle2">
                {{ $t(friendsOnly ? 'party.friendsParties' : 'party.openParties') }}
              </div>
              <q-btn
                flat
                round
                dense
                icon="mdi-refresh"
                :aria-label="$t('common.refresh')"
                :loading="loading"
                :disable="busy"
                @click="loadDirectory"
              />
            </div>
            <p v-if="directory" class="text-caption text-grey-5 q-mb-sm">
              {{ $t(friendsOnly ? 'party.friendsHint' : 'party.openHint') }}
            </p>
            <p v-if="loadError" role="alert" class="text-negative q-mb-none">
              {{ $t('party.loadError') }}
            </p>
            <q-list v-else-if="directory?.parties.length" separator dark>
              <q-item
                v-for="group in directory.parties"
                :key="group.guid"
                clickable
                class="q-px-xs q-py-sm"
                :disable="busy"
                @click="submit({ party_id: group.guid })"
              >
                <q-item-section v-if="group.media_type === 'game'" avatar>
                  <q-icon
                    name="mdi-controller"
                    color="primary"
                    :aria-label="$t('party.gameGroup')"
                  />
                </q-item-section>
                <q-item-section>
                  <q-item-label class="text-weight-medium ellipsis">
                    {{ group.name || group.media_title || $t('party.unnamed') }}
                  </q-item-label>
                  <q-item-label v-if="group.name && group.media_title" class="ellipsis">
                    {{ group.media_title }}
                  </q-item-label>
                  <q-item-label caption class="ellipsis">
                    {{ group.is_owner ? $t('party.yourGroup') : group.owner_name }}
                    · {{ group.member_count }} {{ $t('party.members') }}
                  </q-item-label>
                </q-item-section>
                <q-item-section side>
                  <q-spinner v-if="pending === group.guid" color="primary" />
                  <span v-else class="text-weight-medium text-light-blue-3">
                    {{
                      $t(
                        group.media_type === 'game'
                          ? 'party.playGame'
                          : group.is_member
                            ? 'party.resume'
                            : 'party.join',
                      )
                    }}
                  </span>
                </q-item-section>
              </q-item>
            </q-list>
            <p v-else-if="!loading" class="q-my-lg text-grey-5 text-center" role="status">
              {{ $t('party.noParties') }}
            </p>
          </template>
          <PartyCouch
            v-else-if="tab === 'couch'"
            :suggestion="game"
            @launch="launchCouch"
            @paired="onDialogOK"
          />
          <q-form v-else @submit="submit()">
            <PartyGamePicker v-if="allowGames" class="q-mb-md" v-model="game" />
            <q-input
              v-model.trim="partyName"
              outlined
              dense
              dark
              :label="$t('party.partyName')"
              :placeholder="$t('party.partyNamePlaceholder')"
              maxlength="100"
            />
            <q-toggle
              v-if="!forGame"
              v-model="allowControl"
              class="q-mt-sm"
              :label="$t('party.allowControl')"
              color="primary"
            />
            <PartyGameMode v-if="allowGames" v-model="gameMode" />
            <p class="text-caption text-grey-5" v-if="allowGames && !forGame">
              {{ $t('party.shareHint') }}
            </p>
            <p class="text-caption text-grey-5">
              {{ $t(forGame ? 'party.shareHint' : 'party.allowControlHint') }}
            </p>
            <p v-if="directory" class="text-caption text-grey-5">
              {{ $t(friendsOnly ? 'party.createFriends' : 'party.createOpen') }}
            </p>
            <p v-if="error" class="text-negative" role="alert">{{ error }}</p>
            <div class="row justify-end">
              <q-btn
                type="submit"
                color="primary"
                :label="$t(game ? 'party.createAndPlay' : 'party.createParty')"
                unelevated
                no-caps
                :disable="busy"
                :loading="pending === 'create'"
              />
            </div>
          </q-form>
        </q-card-section>
      </template>
    </q-card>
  </q-dialog>
</template>

<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { useDialogPluginComponent } from 'quasar'
import { useI18n } from 'vue-i18n'
import { useRouter } from 'vue-router'
import { usePartyStore } from 'stores/party'
import PartyDetails from './PartyDetails.vue'
import PartyCouch from './PartyCouch.vue'
import PartyGameMode from './PartyGameMode.vue'
import PartyGamePicker from './PartyGamePicker.vue'

const props = defineProps({
  fromPlayer: Boolean,
  games: Boolean,
  suggestion: { type: Object, default: null },
  mediaId: { type: String, default: null },
  mediaType: { type: String, default: null },
})
defineEmits([...useDialogPluginComponent.emits])
const { dialogRef, onDialogHide, onDialogOK, onDialogCancel } = useDialogPluginComponent()
const { t } = useI18n()
const router = useRouter()
const partyStore = usePartyStore()
const allowGames = computed(() => props.games && !props.fromPlayer && !props.mediaId)
const game = ref(allowGames.value ? props.suggestion : null)
const tab = ref(game.value && !partyStore.isInParty ? 'create' : 'join')
const room = computed(() => partyStore.activeParty)
const gameMode = ref('single')
const canHost = computed(
  () => allowGames.value && partyStore.controlsParty && room.value && !room.value.game_session_id,
)
watch(
  () => room.value?.game_session_id,
  (session) => {
    if (session && !busy.value) onDialogOK()
  },
)
async function setMode(value) {
  if (busy.value) return
  pending.value = 'mode'
  error.value = ''
  try {
    await partyStore.setGameMode(value)
  } catch {
    error.value = t('party.unavailable')
  } finally {
    pending.value = ''
  }
}
const forGame = computed(() => Boolean(game.value) || props.mediaType === 'game')
const partyName = ref('')
const allowControl = ref(false)
const joinCode = ref('')
const validCode = computed(() => /^[a-z0-9]{6}(?:[a-z0-9]{2})?$/i.test(joinCode.value || ''))
const directory = ref(null)
const friendsOnly = computed(() => directory.value?.friends_only)
const loading = ref(false)
const loadError = ref(false)
const error = ref('')
const pending = ref('')
const busy = computed(() => Boolean(pending.value))
watch(tab, () => {
  error.value = ''
})

async function loadDirectory() {
  if (loading.value) return
  loading.value = true
  loadError.value = false
  try {
    directory.value = await partyStore.fetchDirectory()
  } catch {
    directory.value = null
    loadError.value = true
  } finally {
    loading.value = false
  }
}

onMounted(async () => {
  if (partyStore.isInParty) {
    await partyStore.fetchPartyDetails()
    if (!game.value && room.value?.media_type === 'game' && room.value.media_id) {
      game.value = { guid: room.value.media_id, title: room.value.media_title }
    }
  }
  if (!partyStore.isInParty) await loadDirectory()
})

function joinWithCode() {
  if (validCode.value) submit({ party_code: joinCode.value.toUpperCase() })
}

function launchCouch(target) {
  if (!target) return
  onDialogOK()
  return router.push(target)
}

function hostGame(mediaId) {
  const target = partyStore.planGame(mediaId)
  if (!target) return
  onDialogOK()
  return router.push(target)
}

function openGame() {
  const target = partyStore.gameTarget()
  if (!target) return
  onDialogOK()
  return router.push(target)
}

async function submit(invitation) {
  if (busy.value) return
  pending.value = invitation ? invitation.party_id || 'code' : 'create'
  error.value = ''
  try {
    if (!invitation) {
      const chosen = game.value
      await partyStore.createParty(
        chosen?.guid ?? props.mediaId,
        chosen ? 'game' : props.mediaType,
        {
          name: partyName.value || null,
          allowControl: !chosen && allowControl.value,
          gameMode: gameMode.value,
        },
      )
      if (chosen) await hostGame(chosen.guid)
      return
    }
    const party = await partyStore.joinParty(invitation)
    if (party.media_type === 'game') return await openGame()
    onDialogOK()
    if (party.media_id && party.media_id !== props.mediaId) {
      await router.push({
        name: 'play',
        params: { id: party.media_id },
        query: { type: party.media_type },
      })
    }
  } catch (reason) {
    const unavailable = [403, 404].includes(reason.response?.status)
    error.value = t(
      !invitation ? 'party.createError' : unavailable ? 'party.unavailable' : 'party.joinError',
    )
    if (invitation?.party_id && unavailable) await loadDirectory()
  } finally {
    pending.value = ''
  }
}
</script>

<style scoped>
.party-dialog {
  width: 460px;
  max-width: 94vw;
  max-height: 90dvh;
  background: #111;
  border: 1px solid #ffffff20;
  border-radius: 16px;
}
.party-dialog--player {
  width: min(390px, 94vw);
}
</style>
