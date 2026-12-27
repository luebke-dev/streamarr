<template>
  <q-form @submit="submit">
    <q-btn
      flat
      dense
      no-caps
      icon="mdi-chevron-left"
      :label="t('party.couch.title')"
      :disable="busy"
      @click="$emit('close')"
    />
    <h3 class="text-subtitle1 q-my-sm">{{ t('party.couch.useCode') }}</h3>
    <template v-if="!info">
      <q-input
        autofocus
        v-model="code"
        dark
        outlined
        mask="XXXXXXXX"
        :label="t('party.couch.code')"
        :disable="busy"
        autocapitalize="characters"
        autocomplete="off"
      />
    </template>
    <template v-else>
      <div class="text-weight-bold">{{ info.title }}</div>
      <p>{{ t('party.couch.shareWith', { n: info.slot, name: info.screen }) }}</p>
      <p class="text-grey-4 text-body2">{{ t('party.couch.consent') }}</p>
    </template>
    <p v-if="preparing" role="status">{{ t('playPage.preparingRunner') }}</p>
    <p v-if="error" role="alert" class="text-negative q-mt-sm">{{ error }}</p>
    <div class="row justify-end q-gutter-xs q-mt-md">
      <q-btn v-if="info" no-caps flat :disable="busy" @click="reset" :label="t('common.cancel')" />
      <q-btn
        type="submit"
        color="primary"
        unelevated
        no-caps
        :loading="busy"
        :disable="!valid"
        :label="t(info ? 'party.couch.approve' : 'party.couch.review')"
      />
    </div>
  </q-form>
</template>
<script setup>
import { computed, ref, onBeforeUnmount } from 'vue'
import { waitForRunner } from 'src/features/gaming/sessions/waitForRunner'
import { useI18n } from 'vue-i18n'
import { Notify } from 'quasar'
import { couchScreen } from 'src/features/gaming/sessions/coordinatorService'
const emit = defineEmits(['close', 'paired'])
const { t } = useI18n()
const info = ref(null)
const busy = ref(false)
const preparing = ref(false)
let closed = false
onBeforeUnmount(() => {
  closed = true
})
const error = ref('')
const code = ref('')
const valid = computed(() => /^[A-HJ-NP-Z2-9]{8}$/i.test(code.value || ''))
function reset() {
  info.value = null
  error.value = ''
  code.value = ''
}
async function submit() {
  if (busy.value || !valid.value) return
  busy.value = true
  error.value = ''
  const data = { code: code.value.toUpperCase() }
  try {
    if (!info.value) {
      info.value = await couchScreen('preview', data)
    } else {
      await waitForRunner(
        () => couchScreen('approve', { ...data, room: info.value.room }),
        () => closed,
        (value) => {
          preparing.value = value
        },
      )
      if (closed) return
      Notify.create({ type: 'positive', message: t('party.couch.approved') })
      emit('paired')
    }
  } catch (e) {
    reset()
    error.value = t(e.response?.status === 423 ? 'party.couch.busy' : 'party.couch.invalid')
  } finally {
    busy.value = false
  }
}
</script>
