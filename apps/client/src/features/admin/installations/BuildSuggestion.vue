<template>
  <div>
    <div class="row items-center q-gutter-x-xs">
      <q-btn
        flat
        dense
        no-caps
        color="primary"
        icon="mdi-auto-fix"
        :label="t('installations.suggestion')"
        :loading="pending"
        :disable="busy"
        @click="load"
      />
      <q-btn
        v-if="pending || result"
        flat
        dense
        round
        icon="mdi-close"
        :aria-label="t('installations.stopSuggestion')"
        @click="reset"
      />
    </div>
    <p class="text-caption text-grey-5 q-mb-xs">{{ t('installations.suggestionHint') }}</p>
    <p v-if="failure" class="text-caption text-warning" role="status">{{ failure }}</p>
    <q-banner v-if="result" rounded class="bg-grey-10 q-mt-sm">
      <div class="text-subtitle2">
        {{ runnerName(result.runner) }} ·
        {{ t('installations.' + (result.role === 'game' ? 'profile' : result.role)) }}
      </div>
      <code class="suggestion" dir="ltr">{{ result.program.executable }}</code>
      <template #action>
        <q-btn
          flat
          no-caps
          color="primary"
          icon="mdi-check"
          :label="t('installations.applySuggestion')"
          :disable="busy"
          @click="apply"
        />
      </template>
    </q-banner>
  </div>
</template>

<script setup>
import { onUnmounted, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { runnerName } from './buildForms'
import { message, suggestBuild } from './installationService'

const props = defineProps({ job: { type: Object, required: true }, busy: Boolean })
const emit = defineEmits(['apply'])
const { t } = useI18n()
const pending = ref(false)
const result = ref(null)
const failure = ref('')
let request
function reset() {
  request?.abort()
  request = null
  pending.value = false
  result.value = null
  failure.value = ''
}
watch(() => [props.job.id, props.job.attempt, props.job.version].join(':'), reset)
onUnmounted(reset)

async function load() {
  reset()
  const controller = new AbortController()
  request = controller
  pending.value = true
  try {
    const advice = await suggestBuild(props.job, controller.signal)
    if (request === controller) result.value = advice
  } catch (e) {
    if (request === controller) failure.value = message(t, e?.response?.data?.detail)
  } finally {
    if (request === controller) pending.value = false
  }
}
function apply() {
  if (result.value) emit('apply', result.value)
  reset()
}
</script>

<style scoped>
.suggestion {
  overflow-wrap: anywhere;
}
</style>
