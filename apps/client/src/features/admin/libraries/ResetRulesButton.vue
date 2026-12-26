<template>
  <q-btn class="restore" flat no-caps icon="mdi-restore" :label="label" @click="confirm" />
</template>
<script setup>
import { useQuasar } from 'quasar'
import { useI18n } from 'vue-i18n'

const props = defineProps({
  label: { type: String, required: true },
  title: { type: String, required: true },
  message: { type: String, required: true },
})
const emit = defineEmits(['confirm'])
const $q = useQuasar()
const { t } = useI18n()
function confirm() {
  $q.dialog({
    dark: true,
    title: props.title,
    message: props.message,
    ok: { label: props.label, noCaps: true, color: 'negative' },
    cancel: { label: t('common.cancel'), noCaps: true, flat: true },
  }).onOk(() => emit('confirm'))
}
</script>
