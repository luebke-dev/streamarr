<template>
  <CouchPair v-if="joining" @close="joining = false" @paired="$emit('paired')" />
  <section v-else>
    <div class="row q-col-gutter-sm" role="group" :aria-label="t('party.couch.mode')">
      <div v-for="mode in modes" :key="mode.id" class="col">
        <button
          class="couch-option"
          :aria-pressed="split === mode.split"
          @click="split = mode.split"
        >
          <q-icon :name="mode.icon" size="24px" aria-hidden="true" />
          <span>{{ t('party.couch.' + mode.id) }}</span>
        </button>
      </div>
    </div>
    <p class="text-body2 text-grey-4 q-mt-sm q-mb-md">
      {{ t(split ? 'party.couch.splitHint' : 'party.couch.sameHint') }}
    </p>
    <div class="row items-center q-mb-md">
      <label class="col">{{ t('party.couch.players') }}</label>
      <q-btn-toggle
        v-model="count"
        flat
        no-caps
        toggle-color="primary"
        :options="counts"
        :aria-label="t('party.couch.players')"
      />
    </div>
    <q-select
      v-if="split"
      v-model="layout"
      :options="layouts"
      emit-value
      map-options
      dense
      dark
      outlined
      :label="t('party.couch.layout')"
      class="q-mb-md"
    />
    <PartyGamePicker v-model="game" :label="split ? t('party.couch.host') : t('party.pickGame')" />
    <template v-if="split">
      <section v-for="(slot, index) in seats" :key="index" class="screen-options q-mt-sm">
        <div class="row items-center justify-between q-mb-sm">
          <span>{{ t('party.couch.player', { n: index + 2 }) }}</span>
          <q-btn-toggle
            v-model="slot.kind"
            dense
            no-caps
            flat
            toggle-color="primary"
            :options="profiles"
            :aria-label="t('party.couch.player', { n: index + 2 })"
          />
        </div>
        <PartyGamePicker
          v-model="slot.game"
          :label="game ? t('party.couch.sameAs', { game: game.title }) : t('party.pickGame')"
        />
      </section>
      <p class="text-caption text-grey-5 q-mt-sm q-mb-none">{{ t('party.couch.guestHint2') }}</p>
      <p class="text-caption text-grey-5 q-mt-sm q-mb-none" v-if="has('guest')">
        {{ t('party.couch.guestHint') }}
      </p>
      <p class="text-caption text-grey-5 q-mt-sm q-mb-none" v-if="has('account')">
        {{ t('party.couch.accountHint') }}
      </p>
    </template>
    <p v-if="overLimit" role="alert" class="text-warning q-mt-sm q-mb-none">
      {{ t('party.couch.streamLimit', { required: requiredSlots, limit }) }}
    </p>
    <div class="row justify-end q-mt-md">
      <q-btn
        no-caps
        color="primary"
        unelevated
        icon="mdi-controller"
        :label="t('party.couch.start')"
        :disable="!game?.guid || overLimit"
        @click="start"
      />
    </div>
    <q-separator dark class="q-mt-md q-mb-sm" />
    <q-btn
      flat
      no-caps
      align="left"
      class="full-width"
      icon="mdi-cellphone-key"
      :label="t('party.couch.useCode')"
      @click="joining = true"
    />
  </section>
</template>

<script setup>
import { computed, ref, watch } from 'vue'
import { accountPermissions } from 'src/services/accountPermissions'
import { useI18n } from 'vue-i18n'
import { usePartyStore } from 'stores/party'
import PartyGamePicker from './PartyGamePicker.vue'
import CouchPair from './CouchPair.vue'

const props = defineProps({ suggestion: { type: Object, default: null } })
const emit = defineEmits(['launch', 'paired'])
const { t } = useI18n()
const party = usePartyStore()
const game = ref(props.suggestion)
const count = ref(2)
const split = ref(false)
const joining = ref(false)
const layout = ref('auto')
const layouts = computed(() =>
  ['auto', 'horizontal', 'vertical', ...(count.value > 2 ? ['grid'] : [])].map((value) => ({
    value,
    label: t('party.couch.' + value),
  })),
)
const modes = [
  { id: 'same', split: false, icon: 'mdi-controller' },
  { id: 'split', split: true, icon: 'mdi-view-grid-outline' },
]
const counts = [2, 3, 4].map((value) => ({ value, label: String(value) }))
const profiles = computed(() =>
  ['guest', 'account'].map((value) => ({ value, label: t('party.couch.' + value) })),
)
const others = ref(Array.from({ length: 3 }, () => ({ game: null, kind: 'guest' })))
const seats = computed(() => others.value.slice(0, count.value - 1))
const has = (kind) => seats.value.some((s) => s.kind === kind)
const limit = ref(null)
const requiredSlots = computed(() => 1 + seats.value.filter((s) => s.kind === 'guest').length)
const overLimit = computed(
  () => split.value && limit.value !== null && requiredSlots.value > limit.value,
)
watch(count, (n) => {
  if (n === 2 && layout.value === 'grid') layout.value = 'auto'
})
watch(split, async (active, _, onCleanup) => {
  if (!active) return
  let current = true
  onCleanup(() => {
    current = false
  })
  limit.value = null
  try {
    const { max_game_streams: max } = await accountPermissions()
    if (current && Number.isInteger(max) && max >= 0) limit.value = max
  } catch {
    // This is a preflight hint. The server checks capacity on every launch.
  }
})

function start() {
  if (!game.value?.guid || overLimit.value) return
  if (!split.value) return emit('launch', party.planGame(game.value.guid, { pads: count.value }))
  const screens = [{ game: game.value, kind: 'host' }, ...seats.value]
  emit(
    'launch',
    party.planScreens(
      screens.map((s) => {
        const item = s.game || game.value
        return { mediaId: item.guid, title: item.title, kind: s.kind }
      }),
      layout.value,
    ),
  )
}
</script>

<style scoped>
.couch-option {
  background: #ffffff08;
  border: 1px solid #ffffff25;
  border-radius: 12px;
  min-height: 84px;
  width: 100%;
  color: inherit;
  display: flex;
  align-items: center;
  justify-content: center;
  flex-direction: column;
  gap: 6px;
  font: inherit;
  font-weight: 600;
  cursor: pointer;
}
.couch-option[aria-pressed='true'] {
  border-color: var(--q-primary);
  background: color-mix(in srgb, var(--q-primary) 16%, transparent);
}
.screen-options {
  padding: 10px;
  border-radius: 12px;
  background: #ffffff09;
}
</style>
