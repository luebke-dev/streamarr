<template>
  <section class="graphics q-my-md">
    <div class="row items-center q-gutter-x-sm text-subtitle2">
      <q-icon name="mdi-expansion-card" size="21px" />
      <span>{{ t('setupGuide.graphics') }}</span>
    </div>
    <template v-if="checks.graphics">
      <div v-for="(device, index) in checks.graphics.devices" :key="index" class="q-mt-sm">
        <div class="text-body2 text-weight-medium">
          {{ device.name }}
          <span v-if="device.memory"> · {{ (device.memory / 1024).toFixed(1) }} GiB</span>
        </div>
        <div class="text-caption text-grey-5">
          {{ t(device.accessible ? 'setupGuide.gpuAccess' : 'setupGuide.gpuHost') }}
          <span v-if="device.transcoding"> · {{ t('setupGuide.encoderCandidate') }}</span>
        </div>
        <table v-if="device.codecs">
          <caption>
            {{
              t('setupGuide.codecTest')
            }}
            ·
            {{
              new Date(device.tested * 1000).toLocaleDateString()
            }}
          </caption>
          <thead>
            <tr>
              <th>Codec</th>
              <th>{{ t('setupGuide.decode') }}</th>
              <th>{{ t('setupGuide.encode') }}</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="(sample, codec) in device.codecs" :key="codec">
              <th scope="row">{{ codecs[codec] }}</th>
              <td v-for="op in ['decode', 'encode']" :key="op">
                <q-icon
                  :class="sample[op] ? 'text-positive' : 'text-grey-5'"
                  size="18px"
                  role="img"
                  :aria-label="result(sample[op])"
                  :name="
                    sample[op]
                      ? 'mdi-check-circle'
                      : sample[op] === false
                        ? 'mdi-close-circle-outline'
                        : 'mdi-minus'
                  "
                >
                  <q-tooltip>{{ result(sample[op]) }}</q-tooltip>
                </q-icon>
              </td>
            </tr>
          </tbody>
        </table>
        <div v-else class="text-caption text-grey-5">{{ t('setupGuide.untested') }}</div>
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
            t(checks.graphics.gaming_ready ? 'setupGuide.gameReady' : 'setupGuide.gameUnavailable')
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
const props = defineProps({ checks: { type: Object, required: true }, modelValue: Object })
const emit = defineEmits(['update:modelValue'])
const codecs = { h264: 'H.264', hevc: 'HEVC', av1: 'AV1', vp9: 'VP9' }
const labels = { video: 'videoRole', gaming: 'gameRole', ai: 'aiRole' }
const result = (value) =>
  t('setupGuide.' + (value === true ? 'passed' : value === false ? 'notPassed' : 'untested'))
function hint(role) {
  const graphics = props.checks.graphics
  if (role === 'video' && !graphics.docker_ready) return t('setupGuide.noEngine')
  if (role === 'gaming' && !graphics.gaming_ready) return t('setupGuide.gameUnavailable')
  if (role === 'ai') return t('setupGuide.aiHint')
  return ''
}
function options(role) {
  return [
    { value: 'auto', label: t('setupGuide.keep') },
    { value: 'cpu', label: 'CPU' },
    ...props.checks.graphics.devices.flatMap((d, i) =>
      d.roles?.includes(role)
        ? [
            {
              value: d.id,
              label:
                d.name +
                (props.checks.graphics.devices.filter((x) => x.name === d.name).length > 1
                  ? ' (' + (i + 1) + ')'
                  : ''),
            },
          ]
        : [],
    ),
  ]
}
function recommend() {
  const { devices } = props.checks.graphics
  const candidates = (role) => devices.filter((d) => d.roles?.includes(role))
  const video = candidates('video')
    .filter((d) => d.codecs?.h264?.encode)
    .sort((a, b) => Number(a.vendor === 'NVIDIA') - Number(b.vendor === 'NVIDIA'))[0]
  const gaming = candidates('gaming').sort((a, b) => (b.memory || 0) - (a.memory || 0))[0]
  emit('update:modelValue', {
    video: video ? video.id : 'cpu',
    gaming: gaming ? gaming.id : 'auto',
    ai: candidates('ai')[0]?.id || 'auto',
  })
}
const { t } = useI18n()
</script>

<style scoped>
table {
  width: 100%;
  margin: 8px 0 16px;
  font-size: 12px;
  border-collapse: collapse;
}
caption {
  text-align: left;
  color: #aaa;
}
th,
td {
  padding: 4px 0;
  border-bottom: 1px solid #8883;
  text-align: center;
}
th:first-child {
  text-align: left;
}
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
