<template>
  <div class="row items-center q-col-gutter-sm q-mb-sm">
    <div class="col text-body2" role="status">
      <q-icon :name="icon" size="sm" class="q-mr-xs" />
      {{ label }}
    </div>
    <div v-if="summary.mods || admin">
      <q-btn
        v-if="admin"
        flat
        no-caps
        color="primary"
        icon="mdi-package-variant"
        :label="t('installations.manage')"
        @click="emit('manage')"
      />
      <q-btn
        v-if="summary.mods"
        dense
        flat
        round
        icon="mdi-folder-refresh-outline"
        :loading="busy"
        :aria-label="t('installations.reset')"
        @click="ask"
      >
        <q-tooltip>{{ t('installations.reset') }}</q-tooltip>
      </q-btn>
    </div>
  </div>
</template>

<script setup>
import { computed, ref } from 'vue'
import { useQuasar } from 'quasar'
import { useI18n } from 'vue-i18n'
import { resetGameMods } from './coordinatorService'

const props = defineProps({
  guid: { type: String, required: true },
  summary: { type: Object, required: true },
  admin: Boolean,
})
const emit = defineEmits(['manage'])
const { t, te } = useI18n()
const $q = useQuasar()
const busy = ref(false)
const waiting = computed(() => props.summary.state === 'waiting')
const icon = computed(() =>
  waiting.value
    ? 'mdi-clock-outline'
    : props.summary.restriction
      ? 'mdi-lock-outline'
      : 'mdi-folder-network-outline',
)
const label = computed(() => {
  if (waiting.value) return t('installations.awaiting')
  const code = props.summary.restriction
  if (!code) return t('installations.shared', { edition: props.summary.edition })
  const key = 'installations.errors.' + code
  return te(key) ? t(key) : t('playPage.gameSetupRequired')
})
function ask() {
  const game = props.guid
  $q.dialog({
    title: t('installations.reset'),
    message: t('installations.resetHint'),
    cancel: true,
    ok: t('installations.reset'),
  }).onOk(async () => {
    if (game !== props.guid || busy.value) return
    busy.value = true
    try {
      await resetGameMods(game)
      $q.notify({ type: 'positive', message: t('installations.resetDone') })
    } catch {
      $q.notify({ type: 'warning', message: t('installations.resetFailed') })
    } finally {
      busy.value = false
    }
  })
}
</script>
