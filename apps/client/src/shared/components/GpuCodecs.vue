<template>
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
  <div v-else-if="device.probing" class="text-caption text-grey-5" role="status">
    <q-spinner size="14px" /> {{ t('setupGuide.probing') }}
  </div>
  <div v-else class="text-caption text-grey-5">{{ t('setupGuide.untested') }}</div>
</template>
<script setup>
import { useI18n } from 'vue-i18n'
defineProps({ device: { type: Object, required: true } })
const { t } = useI18n()
const codecs = { h264: 'H.264', hevc: 'HEVC', av1: 'AV1', vp9: 'VP9' }
const result = (value) =>
  t('setupGuide.' + (value === true ? 'passed' : value === false ? 'notPassed' : 'untested'))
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
</style>
