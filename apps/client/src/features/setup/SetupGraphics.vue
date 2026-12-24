<template>
  <section class="graphics q-my-md">
    <div class="row items-center q-gutter-x-sm text-subtitle2">
      <q-icon name="mdi-expansion-card" size="21px" />
      <span>{{ t('setupGuide.graphics') }}</span>
    </div>
    <template v-if="checks.graphics">
      <div v-for="(device, index) in checks.graphics.devices" :key="index" class="q-mt-sm">
        <div class="text-body2 text-weight-medium">
          {{ gpuLabel(checks.graphics.devices, device) }}
          <span v-if="device.memory"> · {{ (device.memory / 1024).toFixed(1) }} GiB</span>
        </div>
        <div class="text-caption text-grey-5">
          {{ t(device.accessible ? 'setupGuide.gpuAccess' : 'setupGuide.gpuHost') }}
          <span v-if="device.transcoding"> · {{ t('setupGuide.encoderCandidate') }}</span>
        </div>
        <GpuCodecs :device="device" />
      </div>
      <p v-if="!checks.graphics.devices.length" class="q-mt-sm text-caption">
        {{ t('setupGuide.noDevice') }}
      </p>
      <q-separator class="q-my-sm" />
      <template v-if="modelValue">
        <div class="text-caption text-grey-5">{{ t('setupGuide.plan') }}</div>
        <div v-for="role in ['video', 'gaming', 'ai']" :key="role">
          <q-select
            outlined
            dense
            emit-value
            map-options
            class="q-mt-md"
            :label="t('setupGuide.' + labels[role])"
            :options="options(role)"
            :model-value="modelValue[role] || 'auto'"
            @update:model-value="
              (value) => emit('update:modelValue', { ...modelValue, [role]: value })
            "
          />
          <div class="text-caption text-grey-5 q-mt-xs" v-if="hint(role)">{{ hint(role) }}</div>
        </div>
        <q-btn
          flat
          dense
          no-caps
          color="primary"
          icon="mdi-auto-fix"
          class="q-mt-sm"
          :label="t('setupGuide.recommend')"
          @click="recommend"
        />
      </template>
      <dl v-else>
        <dt>{{ t('setupGuide.videoRole') }}</dt>
        <dd>
          {{
            checks.graphics.encoder === 'cpu'
              ? t('setupGuide.cpuRole')
              : checks.graphics.encoder.toUpperCase()
          }}
        </dd>
        <dt>{{ t('setupGuide.gameRole') }}</dt>
        <dd>
          {{
            t(
              checks.graphics.gaming_ready
                ? 'setupGuide.gameReady'
                : checks.graphics.runner_ready
                  ? 'runner.needsDocker'
                  : 'setupGuide.gameUnavailable',
            )
          }}
        </dd>
      </dl>
      <div v-if="!modelValue" class="text-caption text-grey-5 q-mt-sm">
        {{ t('setupGuide.directPlay') }}
      </div>
    </template>
    <p v-else class="q-mb-none">{{ t(checks.gpu ? 'setupGuide.gpu' : 'setupGuide.gpuHint') }}</p>
  </section>
</template>

<script setup>
import { useI18n } from 'vue-i18n'
import GpuCodecs from 'src/shared/components/GpuCodecs.vue'
import { gpuLabel, gpuChoices } from './gpuChoices'
const props = defineProps({ checks: { type: Object, required: true }, modelValue: Object })
const emit = defineEmits(['update:modelValue'])
const labels = { video: 'videoRole', gaming: 'gameRole', ai: 'aiRole' }
function hint(role) {
  const graphics = props.checks.graphics
  if (role === 'video' && !graphics.video_ready) return t('setupGuide.noEngine')
  if (role === 'gaming' && !graphics.gaming_ready)
    return t(graphics.runner_ready ? 'runner.needsDocker' : 'setupGuide.gameUnavailable')
  if (role === 'ai') return t('setupGuide.aiHint')
  return ''
}
function options(role) {
  return gpuChoices(props.checks.graphics.devices, role, t, props.modelValue?.[role])
}
function recommend() {
  const { devices } = props.checks.graphics
  const candidates = (role) => devices.filter((d) => d.roles?.includes(role))
  const video = candidates('video')
    .filter((d) => d.codecs?.h264?.encode ?? d.encoders?.includes('h264'))
    .sort((a, b) => Number(a.vendor === 'NVIDIA') - Number(b.vendor === 'NVIDIA'))[0]
  const gaming = candidates('gaming').sort((a, b) => (b.memory || 0) - (a.memory || 0))[0]
  emit('update:modelValue', {
    video: video?.id || 'auto',
    gaming: gaming ? gaming.id : 'auto',
    ai: candidates('ai')[0]?.id || 'auto',
  })
}
const { t } = useI18n()
</script>

<style scoped>
.graphics {
  padding: 14px;
  border: 1px solid #8885;
  border-radius: 10px;
  overflow-wrap: anywhere;
}
dl {
  margin: 0;
  display: grid;
  grid-template-columns: auto 1fr;
  gap: 6px 16px;
}
dt {
  font-weight: 500;
}
dd {
  margin: 0;
}
@media (max-width: 599px) {
  dl {
    display: block;
  }
  dt {
    margin-top: 8px;
  }
}
</style>
