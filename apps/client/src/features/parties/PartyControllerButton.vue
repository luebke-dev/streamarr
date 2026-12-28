<template>
  <q-btn
    v-if="action"
    :disable="disabled"
    :loading="pending"
    :icon="icon"
    :aria-label="label"
    :label="compact ? undefined : label"
    :round="compact"
    dense
    no-caps
    :color="action === 'claim' ? 'primary' : undefined"
    :flat="action !== 'claim'"
    :unelevated="action === 'claim'"
    class="q-px-sm"
    :data-party-action="action"
    @click="change"
  >
    <q-tooltip>{{ label }}</q-tooltip>
  </q-btn>
</template>

<script setup>
import { computed, ref } from 'vue'
import { useQuasar } from 'quasar'
import { useI18n } from 'vue-i18n'
import { usePartyStore } from 'src/features/parties/party'
import { useAuthStore } from 'src/shared/session/auth'

const props = defineProps({ compact: Boolean, recipient: Object })
const $q = useQuasar()
const { t } = useI18n()
const party = usePartyStore()
const auth = useAuthStore()
const pending = ref(false)
const room = computed(() => party.activeParty)
const single = computed(() => room.value?.game_mode === 'single')
const viewer = computed(() => party.connectedMembers.find((m) => m.user_id === auth.user?.guid))
const action = computed(() => {
  if (auth.user?.party_control === false) return null
  const me = viewer.value
  if (!me || !room.value?.game_session_id || room.value.controllers_available == null) return null
  if (props.recipient)
    return single.value &&
      me.controller &&
      props.recipient.watching &&
      props.recipient.user_id !== me.user_id
      ? 'pass'
      : null
  if (!me.controller) return 'claim'
  if (me.user_id !== room.value.game_host_id) return 'unclaim'
  return null
})
const full = computed(
  () => action.value === 'claim' && !single.value && room.value?.controllers_available === 0,
)
const disabled = computed(() => party.controllerBusy || full.value)
const icon = computed(
  () =>
    ({ claim: 'mdi-controller', unclaim: 'mdi-controller-off', pass: 'mdi-account-switch' })[
      action.value
    ],
)
const label = computed(() => {
  if (action.value === 'pass') return t('party.passTo', { name: props.recipient.username })
  if (action.value === 'unclaim') return t('party.releasePad')
  return t(full.value ? 'party.padsFull' : 'party.claimPad')
})
async function change() {
  if (disabled.value || !action.value) return
  pending.value = true
  try {
    await party.changeController(action.value, props.recipient?.user_id)
  } catch (error) {
    $q.notify({
      type: 'warning',
      message: t(error.response?.status === 409 ? 'party.padBusy' : 'party.unavailable'),
    })
  } finally {
    pending.value = false
  }
}
</script>
