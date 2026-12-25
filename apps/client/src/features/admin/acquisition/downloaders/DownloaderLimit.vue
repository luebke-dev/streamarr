<template>
  <q-btn
    class="rate"
    flat
    dense
    no-caps
    icon="mdi-speedometer"
    :label="caption"
    :aria-label="label('title') + ' · ' + entry.label + ' · ' + caption"
    :disable="monitor.changing || monitor.saving"
    @click="open"
  >
    <q-tooltip>{{ label('title') }}</q-tooltip>
  </q-btn>
  <q-dialog v-model="editing" :persistent="monitor.changing">
    <q-card dark class="limit-card">
      <q-form @submit.prevent="save">
        <q-card-section class="q-pb-sm">
          <div class="text-overline text-grey-5 ellipsis">{{ entry.label }}</div>
          <div class="text-h6">{{ label('title') }}</div>
        </q-card-section>
        <q-card-section>
          <q-input
            outlined
            dense
            dark
            type="number"
            inputmode="numeric"
            autofocus
            :model-value="draft"
            min="0"
            max="976562"
            step="1"
            suffix="KiB/s"
            :label="label('input')"
            :error="!valid"
            :error-message="label('range', { min })"
            :hint="label('hint')"
            @update:model-value="draft = String($event ?? '')"
          />
          <div class="presets">
            <q-btn
              v-for="value in presets"
              :key="value"
              no-caps
              rounded
              dense
              :outline="draft !== String(value)"
              :color="draft === String(value) ? 'primary' : 'grey-5'"
              :label="format(value)"
              :aria-pressed="draft === String(value)"
              @click="draft = String(value)"
            />
          </div>
          <p v-if="failed" class="text-negative q-mt-md q-mb-none" role="alert">
            {{ t('adminDownloaders.activity.controlFailed') }}
          </p>
        </q-card-section>
        <q-card-actions align="right" class="q-pa-md">
          <q-btn
            flat
            no-caps
            v-close-popup
            :disable="monitor.changing"
            :label="t('common.cancel')"
          />
          <q-btn
            unelevated
            no-caps
            color="primary"
            type="submit"
            :loading="monitor.changing"
            :disable="!valid"
            :label="t('common.save')"
          />
        </q-card-actions>
      </q-form>
    </q-card>
  </q-dialog>
</template>

<script setup>
import { ref, computed } from 'vue'
import { useI18n } from 'vue-i18n'

const props = defineProps({
  entry: { type: Object, required: true },
  monitor: { type: Object, required: true },
  torrent: Boolean,
})
const { t, locale } = useI18n()
const label = (name, args) => t('adminDownloaders.limit.' + name, args)
const editing = ref(false)
const failed = ref(false)
const draft = ref('')
const presets = [0, 1024, 5120, 10240]
const min = computed(() => (props.torrent ? 16 : 1))
const valid = computed(() => {
  const rate = Number(draft.value)
  return /^\d+$/.test(draft.value) && (rate === 0 || (rate >= min.value && rate <= 976562))
})
function format(kib) {
  if (!kib) return label('unlimited')
  if (kib % 1024 === 0) return (kib / 1024).toLocaleString(locale.value) + ' MiB/s'
  return kib.toLocaleString(locale.value) + ' KiB/s'
}
const caption = computed(() => format(props.monitor.snapshot.speed_limit_kbps))
function open() {
  draft.value = String(props.monitor.snapshot.speed_limit_kbps)
  failed.value = false
  editing.value = true
}
async function save() {
  if (!valid.value || props.monitor.changing) return
  failed.value = !(await props.monitor.setLimit(props.entry.guid, Number(draft.value)))
  if (!failed.value) editing.value = false
}
</script>

<style scoped lang="scss">
.rate {
  min-height: 40px;
  padding-inline: 8px;
  font-size: 13px;
}
.limit-card {
  width: min(440px, 94vw);
  border-radius: 16px;
}
.presets {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-top: 20px;
  .q-btn {
    font-size: 12px;
    padding: 5px 11px;
  }
}
@media (max-width: 425px) {
  .presets {
    display: grid;
    grid-template-columns: 1fr 1fr;
  }
}
</style>
