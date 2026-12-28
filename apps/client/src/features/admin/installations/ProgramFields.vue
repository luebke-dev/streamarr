<template>
  <div class="q-gutter-y-md">
    <q-input
      outlined
      autocomplete="off"
      required
      maxlength="512"
      :list="id"
      v-model="command.executable"
      :label="t(setup ? 'installations.setupFile' : 'installations.program')"
      :hint="t('installations.relative')"
    />
    <datalist :id="id">
      <option v-for="name in programs" :value="name" :key="name" />
    </datalist>
    <q-input
      outlined
      dense
      v-model="command.working"
      :label="t('installations.cwd')"
      maxlength="512"
    />
    <StringList
      v-model="command.arguments"
      :label="t('installations.arguments')"
      :limit="24"
      :maxlength="256"
    />
    <template v-if="step">
      <q-input
        outlined
        dense
        v-model.trim="command.purpose"
        :label="t('installations.purpose')"
        maxlength="256"
        required
      />
      <q-input
        outlined
        dense
        v-model.trim="command.changes"
        :label="t('installations.changes')"
        maxlength="512"
        required
      />
    </template>
  </div>
</template>
<script setup>
import { useId } from 'vue'
import { useI18n } from 'vue-i18n'
import StringList from './StringList.vue'
const { t } = useI18n()
const command = defineModel({ type: Object, required: true })
defineProps({ programs: { type: Array, required: true }, step: Boolean, setup: Boolean })
const id = useId()
</script>
