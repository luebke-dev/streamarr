<template>
  <q-form class="q-gutter-y-md" @submit="emit('action', action, { sharing: rules })">
    <div>
      <div class="text-subtitle1 text-weight-medium">{{ t('installations.sharing') }}</div>
      <div class="text-caption">{{ t('installations.activeSeats', { n: job.seats }) }}</div>
    </div>
    <q-banner rounded v-if="store" class="bg-grey-10 text-warning">{{
      t('installations.storeHint', { store })
    }}</q-banner>
    <q-toggle
      v-if="action === 'sharing'"
      v-model="rules.requires_separate_installation"
      :label="t('installations.separate')"
    />
    <template v-if="!rules.requires_separate_installation">
      <q-select
        outlined
        multiple
        emit-value
        map-options
        use-chips
        v-model="rules.players"
        :max-values="256"
        :options="options.players"
        option-label="name"
        option-value="id"
        :label="t('installations.players')"
        :hint="t(store ? 'installations.assign' : 'installations.eligible')"
      />
      <q-input
        v-model.number="rules.seats"
        outlined
        required
        type="number"
        step="1"
        :min="store ? 1 : 0"
        :max="64"
        :label="t('installations.seats')"
        :hint="t(store ? 'installations.copies' : 'installations.unlimited')"
      />
    </template>
    <div class="row justify-end">
      <q-btn
        type="submit"
        unelevated
        no-caps
        color="primary"
        icon="mdi-check"
        :label="t('installations.action.' + action)"
        :loading="busy"
        :disable="!compatibleSharing(job, rules)"
      />
    </div>
  </q-form>
</template>
<script setup>
import { ref, computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { newSharing, compatibleSharing, stores } from './buildForms'
const props = defineProps({
  job: { type: Object, required: true },
  options: { type: Object, required: true },
  busy: Boolean,
})
const { t } = useI18n()
const emit = defineEmits(['action'])
const rules = ref(newSharing(props.job))
const store = computed(() => stores[props.job.source])
const action = computed(
  () => ({ review: 'publish', published: 'sharing', superseded: 'rollback' })[props.job.phase],
)
</script>
