<template>
  <section
    v-if="game || jobs.length || error"
    class="q-mb-lg"
    :aria-label="t('installations.title')"
  >
    <div class="row items-center q-mb-sm">
      <h2 class="text-h6 q-my-none col">{{ t('installations.title') }}</h2>
      <q-btn
        v-if="game"
        flat
        dense
        no-caps
        icon="mdi-folder-plus-outline"
        :label="t('installations.register')"
        @click="registering = true"
      />
    </div>
    <div v-if="error" role="alert" class="text-warning">{{ t('installations.unavailable') }}</div>
    <div v-else-if="game && !jobs.length && !busy" class="text-caption text-grey-5">
      {{ t('installations.empty') }}
    </div>
    <q-card v-for="job in jobs" :key="job.id" flat bordered class="q-mb-sm">
      <q-item clickable @click="selected = job.id">
        <q-item-section avatar>
          <q-icon
            :name="phaseIcon(job.phase)"
            :color="job.reason ? 'warning' : 'primary'"
            size="md"
          />
        </q-item-section>
        <q-item-section>
          <q-item-label class="text-weight-medium ellipsis">{{
            game ? job.edition : job.game_title
          }}</q-item-label>
          <q-item-label caption lines="2">{{ job.release }}</q-item-label>
          <q-item-label class="text-caption text-primary">{{
            t('installations.phase.' + job.phase)
          }}</q-item-label>
        </q-item-section>
        <q-item-section side><q-icon name="mdi-chevron-right" /></q-item-section>
      </q-item>
    </q-card>
    <div class="row justify-end q-gutter-xs items-center" v-if="offset || more">
      <q-btn
        flat
        round
        dense
        icon="mdi-chevron-left"
        :disable="busy || !offset"
        :aria-label="t('common.back')"
        @click="read(offset - limit)"
      />
      <span>{{ offset + 1 }}–{{ offset + jobs.length }}</span>
      <q-btn
        flat
        round
        dense
        icon="mdi-chevron-right"
        :disable="busy || !more"
        :aria-label="t('installations.next')"
        @click="read(offset + limit)"
      />
    </div>
    <q-dialog v-if="game" v-model="registering">
      <RegisterPackage :game="game" @created="created" />
    </q-dialog>
    <q-dialog :model-value="!!selected" :maximized="$q.screen.lt.sm" @hide="closed">
      <InstallationDialog
        v-if="selected"
        :key="selected"
        :id="selected"
        @updated="changed = true"
      />
    </q-dialog>
  </section>
</template>
<script setup>
import { ref, defineAsyncComponent } from 'vue'
import { useI18n } from 'vue-i18n'
import { usePageRefresh } from 'src/shared/composables/usePageRefresh'
import { listBuilds } from './installationService'
import { phaseIcon } from './buildForms'
const RegisterPackage = defineAsyncComponent(() => import('./RegisterPackage.vue'))
const InstallationDialog = defineAsyncComponent(() => import('./InstallationDialog.vue'))
const props = defineProps({ game: String })
const emit = defineEmits(['updated'])
const { t } = useI18n()
const jobs = ref([])
const busy = ref(false)
const more = ref(false)
const error = ref(false)
const registering = ref(false)
const selected = ref('')
const changed = ref(false)
const offset = ref(0)
const limit = 6
let generation = 0
async function read(start = offset.value) {
  const token = ++generation
  busy.value = true
  try {
    const result = await listBuilds(props.game, start, limit)
    if (token !== generation) return
    if (!result.items.length && start) return await read(0)
    jobs.value = result.items
    more.value = result.more
    offset.value = start
    error.value = false
  } catch {
    if (token === generation) error.value = true
  } finally {
    if (token === generation) busy.value = false
  }
}
function created(job) {
  registering.value = false
  selected.value = job.id
  changed.value = true
}
function closed() {
  selected.value = ''
  void read()
  if (changed.value) emit('updated')
  changed.value = false
}
usePageRefresh(read, 20000, {
  enabled: () => !selected.value && !registering.value,
  immediate: true,
})
</script>
