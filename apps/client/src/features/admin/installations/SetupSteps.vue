<template>
  <div>
    <div class="row items-center q-pb-sm">
      <strong class="col">{{
        t(personal ? 'installations.initialize' : 'installations.before')
      }}</strong>
      <q-btn
        flat
        dense
        no-caps
        icon="mdi-plus"
        color="primary"
        :disable="steps.length >= 6"
        :label="t('common.add')"
        @click="add"
      />
    </div>
    <div class="text-caption text-grey-5">
      {{ t(personal ? 'installations.initializeHint' : 'installations.beforeHint') }}
    </div>
    <q-card flat bordered v-for="(_, i) in steps" :key="i" class="q-mt-sm">
      <q-card-section>
        <div class="row items-center justify-between q-mb-sm">
          <strong>{{ t('installations.step', { n: i + 1 }) }}</strong>
          <q-btn
            dense
            flat
            no-caps
            icon="mdi-minus-circle-outline"
            :label="t('common.remove')"
            @click="steps = steps.filter((_, j) => i !== j)"
          />
        </div>
        <ProgramFields v-model="steps[i]" step :programs="programs" />
      </q-card-section>
    </q-card>
  </div>
</template>
<script setup>
import { useI18n } from 'vue-i18n'
import { program } from './buildForms'
import ProgramFields from './ProgramFields.vue'
const { t } = useI18n()
const steps = defineModel({ type: Array, required: true })
defineProps({ programs: { type: Array, required: true }, personal: Boolean })
function add() {
  steps.value = [...steps.value, { ...program(), purpose: '', changes: '' }]
}
</script>
