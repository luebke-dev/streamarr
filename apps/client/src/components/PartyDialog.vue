<template>
  <q-dialog ref="dialogRef" :position="fromPlayer ? 'right' : 'standard'" @hide="onDialogHide">
    <q-card
      class="party-dialog column no-wrap"
      :class="{ 'party-dialog--player': fromPlayer }"
      dark
    >
      <q-card-section class="row items-center no-wrap q-py-sm">
        <div class="col text-h6">{{ $t('watchParty.title') }}</div>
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
          <q-tab name="join" :label="$t('watchParty.groups')" />
          <q-tab name="create" :label="$t('watchParty.create')" />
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
                :label="$t('watchParty.partyCode')"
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
                :label="$t('watchParty.join')"
                :disable="busy || !validCode"
                :loading="pending === 'code'"
              />
            </q-form>
            <div v-if="error" class="text-negative q-mt-sm" role="alert">{{ error }}</div>
            <div class="row items-center no-wrap q-mt-md">
              <div class="col text-subtitle2">
                {{ $t(friendsOnly ? 'watchParty.friendsParties' : 'watchParty.openParties') }}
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
              {{ $t(friendsOnly ? 'watchParty.friendsHint' : 'watchParty.openHint') }}
            </p>
            <p v-if="loadError" role="alert" class="text-negative q-mb-none">
              {{ $t('watchParty.loadError') }}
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
                    :aria-label="$t('watchParty.gameGroup')"
                  />
                </q-item-section>
                <q-item-section>
                  <q-item-label class="text-weight-medium ellipsis">
                    {{ group.name || group.media_title || $t('watchParty.unnamed') }}
                  </q-item-label>
                  <q-item-label v-if="group.name && group.media_title" class="ellipsis">
                    {{ group.media_title }}
                  </q-item-label>
                  <q-item-label caption class="ellipsis">
                    {{ group.is_owner ? $t('watchParty.yourGroup') : group.owner_name }}
                    · {{ group.member_count }} {{ $t('watchParty.members') }}
                  </q-item-label>
                </q-item-section>
                <q-item-section side>
                  <q-spinner v-if="pending === group.guid" color="primary" />
                  <span v-else class="text-weight-medium text-light-blue-3">
                    {{
                      $t(
                        group.media_type === 'game'
                          ? 'watchParty.playGame'
                          : group.is_member
                            ? 'watchParty.resume'
                            : 'watchParty.join',
                      )
                    }}
                  </span>
                </q-item-section>
              </q-item>
            </q-list>
            <p v-else-if="!loading" class="q-my-lg text-grey-5 text-center" role="status">
              {{ $t('watchParty.noParties') }}
            </p>
          </template>
          <q-form v-else @submit="submit()">
            <q-input
              v-model.trim="partyName"
              outlined
              dense
              dark
              :label="$t('watchParty.partyName')"
              :placeholder="$t('watchParty.partyNamePlaceholder')"
              maxlength="100"
            />
            <q-toggle
              v-if="mediaType !== 'game'"
              v-model="allowControl"
              class="q-mt-sm"
              :label="$t('watchParty.allowControl')"
              color="primary"
            />
            <p class="text-caption text-grey-5">
              {{
                $t(mediaType === 'game' ? 'watchParty.shareHint' : 'watchParty.allowControlHint')
              }}
            </p>
            <p v-if="directory" class="text-caption text-grey-5">
              {{ $t(friendsOnly ? 'watchParty.createFriends' : 'watchParty.createOpen') }}
            </p>
            <p v-if="error" class="text-negative" role="alert">{{ error }}</p>
            <div class="row justify-end">
              <q-btn
                type="submit"
                color="primary"
                :label="$t('watchParty.createParty')"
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

const props = defineProps({
  fromPlayer: Boolean,
  mediaId: { type: String, default: null },
  mediaType: { type: String, default: null },
})
defineEmits([...useDialogPluginComponent.emits])
const { dialogRef, onDialogHide, onDialogOK, onDialogCancel } = useDialogPluginComponent()
const { t } = useI18n()
const router = useRouter()
const partyStore = usePartyStore()
const tab = ref('join')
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
  if (partyStore.isInParty) await partyStore.fetchPartyDetails()
  if (!partyStore.isInParty) await loadDirectory()
})

function joinWithCode() {
  if (validCode.value) submit({ party_code: joinCode.value.toUpperCase() })
}

function openGame() {
  const party = partyStore.activeParty
  if (party?.media_type !== 'game' || !party.media_id || !party.game_session_id) return
  onDialogOK()
  return router.push({
    name: 'play',
    params: { id: party.media_id },
    query: { type: 'game', mode: 'join', session: party.game_session_id, party: party.guid },
  })
}

async function submit(invitation) {
  if (busy.value) return
  pending.value = invitation ? invitation.party_id || 'code' : 'create'
  error.value = ''
  try {
    if (!invitation) {
      await partyStore.createParty(props.mediaId, props.mediaType, {
        name: partyName.value || null,
        allowControl: allowControl.value,
      })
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
      !invitation
        ? 'watchParty.createError'
        : unavailable
          ? 'watchParty.unavailable'
          : 'watchParty.joinError',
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
