<template>
  <section class="q-gutter-y-sm">
    <div class="text-subtitle1">{{ t('installations.inspect') }}</div>
    <p class="text-body2 text-warning">{{ t('installations.untrusted') }}</p>
    <template v-if="command">
      <div v-for="[key, value] in fields" :key="key">
        <div class="text-caption text-grey-5">{{ t('installations.' + key) }}</div>
        <code dir="ltr">{{ value }}</code>
      </div>
    </template>
    <template v-else-if="job.proposal">
      <q-linear-progress v-if="loading" indeterminate />
      <div v-if="src" class="relative-position">
        <img
          :src="src"
          class="block full-width"
          :alt="t('installations.preview')"
          @load="loaded"
          @error="failed = true"
        />
        <span v-if="point" aria-hidden="true" class="marker" :style="point" />
      </div>
      <div v-if="failed || missingTarget" class="text-warning" role="alert">
        {{ t('installations.errors.screen_changed') }}
      </div>
      <div v-else>{{ inputLabel }}</div>
    </template>
    <div v-if="expired" class="text-warning" role="status">
      {{ t('installations.errors.approval_changed') }}
    </div>
    <p v-else class="text-caption">
      {{ t('installations.expires', { time: new Date(expiry * 1000).toLocaleTimeString() }) }}
    </p>
    <div class="row q-gutter-xs justify-end">
      <q-btn
        flat
        no-caps
        :label="t('installations.action.reject_step')"
        :disable="busy"
        @click="emit('action', 'reject_step')"
      />
      <q-btn
        unelevated
        no-caps
        color="primary"
        :disable="expired || !code || (!command && (!size || failed || missingTarget))"
        :loading="busy"
        :label="t('installations.action.' + action)"
        @click="emit('action', action, { approval: code })"
      />
    </div>
  </section>
</template>
<script setup>
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { reviewImage } from './installationService'
const props = defineProps({ job: { type: Object, required: true }, busy: Boolean })
const emit = defineEmits(['action'])
const { t } = useI18n()
const command = computed(() => props.job.operation?.operation)
const input = computed(() => props.job.proposal?.action)
const missingTarget = computed(
  () => input.value?.action === 'destination' && !props.job.destination,
)
const expiry = computed(() => command.value?.expires || props.job.proposal?.expires)
const expired = ref(true)
watch(
  expiry,
  (timestamp, _, cleanup) => {
    const validFor = (timestamp || 0) * 1000 - Date.now()
    expired.value = !(validFor > 0)
    if (expired.value) return
    const timer = setTimeout(() => {
      expired.value = true
    }, validFor)
    cleanup(() => clearTimeout(timer))
  },
  { immediate: true },
)
const code = computed(() => props.job.operation?.approval || props.job.proposal?.approval)
const action = computed(() => (command.value ? 'approve_step' : 'approve_input'))
const fields = computed(() => {
  const c = command.value
  return c
    ? [
        ['command', JSON.stringify(c.executable)],
        ['commandArguments', JSON.stringify(c.arguments)],
        ['cwd', JSON.stringify(c.working)],
        ['purpose', c.purpose],
        ['changes', c.changes],
        ['runner', [c.image, c.runner_pin].filter(Boolean).join('\n')],
        ['executableHash', c.sha256],
        ['packageHash', c.stamp],
        ['attempt', c.attempt],
      ]
    : []
})
const loading = ref(false)
const failed = ref(false)
const src = ref('')
const size = ref(null)
function loaded(event) {
  size.value = [event.target.naturalWidth, event.target.naturalHeight]
}
const point = computed(() => {
  if (!size.value || input.value?.action !== 'click') return
  return {
    left: (100 * input.value.x) / size.value[0] + '%',
    top: (100 * input.value.y) / size.value[1] + '%',
  }
})
const inputLabel = computed(() =>
  input.value?.action === 'click'
    ? t('installations.click', {
        x: input.value.x,
        y: input.value.y,
        purpose: t('installations.intent.' + input.value.purpose),
      })
    : t('installations.enter', { path: props.job.destination }),
)
watch(
  [code, expired],
  async (_, prev, cleanup) => {
    let stale = false
    cleanup(() => {
      stale = true
      if (src.value) URL.revokeObjectURL(src.value)
      src.value = ''
    })
    size.value = null
    loading.value = false
    if (!input.value || expired.value) return
    loading.value = true
    failed.value = false
    try {
      const blob = await reviewImage(props.job.id)
      if (!stale) src.value = URL.createObjectURL(blob)
    } catch {
      if (!stale) failed.value = true
    } finally {
      if (!stale) loading.value = false
    }
  },
  { immediate: true },
)
</script>
<style scoped>
.marker {
  position: absolute;
  transform: translate(-50%, -50%);
  border: 2px solid #fff;
  width: 21px;
  height: 21px;
  border-radius: 50%;
  box-shadow:
    0 0 0 3px #f52,
    0 0 0 4px #000b;
}
</style>
