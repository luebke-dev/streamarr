<template>
  <q-dialog
    :aria-label="choice.title"
    :model-value="true"
    :persistent="busy"
    @update:model-value="emit('close')"
  >
    <q-card class="stream-choice">
      <q-card-section class="row items-start no-wrap q-gutter-x-sm">
        <div class="col">
          <div class="text-overline text-grey-5">{{ t('viewingHistory.liveGame') }}</div>
          <div class="text-h6">{{ choice.title }}</div>
        </div>
        <q-btn
          round
          flat
          dense
          icon="mdi-close"
          :aria-label="t('common.close')"
          :disable="busy"
          @click="emit('close')"
        />
      </q-card-section>
      <q-card-section v-if="confirmEnd" class="q-pt-none">
        <div role="alert">{{ t('viewingHistory.confirmEndGame') }}</div>
        <div class="row justify-end q-mt-md q-gutter-sm">
          <q-btn
            flat
            no-caps
            :label="t('common.cancel')"
            :disable="busy"
            @click="confirmEnd = false"
          />
          <q-btn
            unelevated
            no-caps
            color="negative"
            :label="t('viewingHistory.endStream')"
            :loading="busy"
            @click="act('stop')"
          />
        </div>
      </q-card-section>
      <template v-else>
        <q-card-section v-if="choice.players" class="q-pt-none">
          <q-select
            v-if="choice.players.length > 1"
            outlined
            dense
            emit-value
            map-options
            v-model="index"
            :label="t('viewingHistory.sourceDevice')"
            :disable="busy"
            :options="
              choice.players.map((player, value) => ({ label: deviceName(player, value), value }))
            "
          />
          <div v-else class="text-grey-4">{{ deviceName(source, 0) }}</div>
        </q-card-section>
        <q-list class="q-pb-sm">
          <q-item
            v-for="option in actions"
            :key="option.value"
            clickable
            :disable="busy || option.disabled"
            :data-action="option.value"
            @click="act(option.value)"
          >
            <q-item-section avatar>
              <q-icon
                :name="option.icon"
                :color="option.value === 'stop' ? 'negative' : 'primary'"
              />
            </q-item-section>
            <q-item-section>
              <q-item-label>{{ option.label }}</q-item-label>
              <q-item-label v-if="option.hint" caption>{{ option.hint }}</q-item-label>
            </q-item-section>
          </q-item>
        </q-list>
      </template>
      <q-linear-progress v-if="busy" indeterminate />
      <q-card-section v-if="error" class="text-negative q-pt-none" role="alert">{{
        error
      }}</q-card-section>
    </q-card>
  </q-dialog>
</template>

<script setup>
import { computed, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { canJoinGame } from 'src/features/gaming/sessions/gameSessions'

const props = defineProps({
  choice: { type: Object, required: true },
  busy: Boolean,
  error: String,
})
const emit = defineEmits(['choose', 'close'])
const { t } = useI18n()
const index = ref(0)
const confirmEnd = ref(false)
const source = computed(() => props.choice.players?.[index.value])
const actions = computed(() => {
  const game = props.choice.game
  const full = !!game && !canJoinGame(game)
  const local = source.value?.local
  const options = [
    {
      value: 'takeover',
      icon: local ? 'mdi-play-circle-outline' : 'mdi-monitor-arrow-down',
      label: t(local ? 'viewingHistory.openPlayer' : 'viewingHistory.takeOverGame'),
      hint:
        !local &&
        t(
          full
            ? 'viewingHistory.twoDevices'
            : game
              ? 'viewingHistory.takeOverHint'
              : 'viewingHistory.transferHint',
        ),
      disabled: full,
    },
  ]
  if (game)
    options.push({
      value: 'join',
      icon: 'mdi-controller',
      label: t('viewingHistory.joinGame'),
      hint: !full && t('viewingHistory.joinHint'),
      disabled: full,
    })
  options.push({
    value: 'stop',
    icon: 'mdi-stop-circle-outline',
    label: t('viewingHistory.endStream'),
    hint: source.value?.game_session_id && t('viewingHistory.companionHint'),
  })
  return options
})
function deviceName(device, value) {
  if (device.local) return t('viewingHistory.thisDevice')
  if (device.game_session_id) return t('viewingHistory.companionDevice', { title: device.name })
  return (
    device.name ||
    (props.choice.players.length > 1
      ? t('viewingHistory.numberedDevice', { n: value + 1 })
      : t('viewingHistory.remoteGame'))
  )
}
function act(action) {
  if (action === 'stop' && props.choice.game && !confirmEnd.value) confirmEnd.value = true
  else emit('choose', action, index.value)
}
</script>

<style scoped>
.stream-choice {
  width: 420px;
  max-width: 94vw;
  border-radius: 16px;
  overflow-wrap: anywhere;
}
.stream-choice .q-item {
  min-height: 60px;
}
</style>
