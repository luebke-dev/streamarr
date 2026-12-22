<template>
  <div class="transcode-options">
    <div class="format-group">
      <h3>{{ t('transcoding.output') }}</h3>
      <p>{{ t(local ? 'transcoding.hostHint' : 'transcoding.outputHint') }}</p>
      <div class="fields">
        <q-select
          dark
          outlined
          dense
          stack-label
          emit-value
          map-options
          hide-bottom-space
          :model-value="model.max_resolution"
          :display-value="sizes[model.max_resolution] || inherited(sizes[defaults?.max_resolution])"
          :label="t('transcoding.maxResolution')"
          :options="choices(sizes)"
          :clearable="local"
          @update:model-value="set('max_resolution', $event)"
        />
        <q-select
          v-for="(names, key) in codecs"
          :key="key"
          dark
          outlined
          dense
          stack-label
          multiple
          emit-value
          map-options
          hide-bottom-space
          :model-value="model[key] || []"
          :label="t('transcoding.' + key)"
          :options="choices(names)"
          :display-value="codecText(key, names)"
          :clearable="local && Boolean(model[key]?.length)"
          @update:model-value="set(key, $event?.length ? $event : local ? null : [])"
        />
      </div>
      <p v-if="incompatible" class="text-warning" role="status">
        {{ t('transcoding.incompatible') }}
      </p>
      <slot name="bitrates" />
    </div>

    <div class="format-group">
      <div class="row items-center q-gutter-x-sm">
        <h3>FFmpeg</h3>
        <span v-if="local && containers" class="runtime">Docker</span>
      </div>
      <p>{{ t('transcoding.qualityHint') }}</p>
      <div class="fields">
        <q-input
          v-for="({ min, max }, key) in tuning"
          :key="key"
          :name="key"
          :model-value="model[key]"
          type="number"
          inputmode="numeric"
          step="1"
          dark
          outlined
          dense
          stack-label
          hide-bottom-space
          :label="t('transcoding.' + key)"
          :min="min"
          :max="max"
          :clearable="local"
          :placeholder="local ? inherited(defaults?.[key]) : undefined"
          :suffix="key === 'hls_segment_duration' ? 's' : undefined"
          :error="!validField(key, model[key], local)"
          :error-message="t('transcoding.range', { min, max })"
          @update:model-value="set(key, $event === '' || $event == null ? null : Number($event))"
        />
        <q-input
          v-if="containers || (local && model.ffmpeg_image != null)"
          :model-value="model.ffmpeg_image"
          dark
          outlined
          dense
          stack-label
          hide-bottom-space
          class="full"
          spellcheck="false"
          autocapitalize="off"
          :label="t('transcoding.image')"
          :hint="t('transcoding.imageHint')"
          :clearable="local"
          :required="!local"
          maxlength="255"
          :placeholder="local ? defaults?.ffmpeg_image : ''"
          @update:model-value="set('ffmpeg_image', $event?.trim() || null)"
        />
      </div>
    </div>
    <div v-if="local && Object.keys(model).length" class="reset">
      <q-btn
        flat
        dense
        no-caps
        icon="mdi-restore"
        :label="t('transcoding.reset')"
        @click="model = {}"
      />
    </div>
  </div>
</template>

<script setup>
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { codecs, effectiveCodecs, sizes, tuning, validField } from './transcoding'

const { t } = useI18n()
const model = defineModel({ type: Object, required: true })
const props = defineProps({
  local: Boolean,
  containers: Boolean,
  defaults: Object,
})

const choices = (labels) => Object.entries(labels).map(([value, label]) => ({ value, label }))
const inherited = (value) =>
  value == null ? t('transcoding.default') : t('transcoding.inherit', { value })
function codecText(key, names) {
  const values = model.value[key]
  if (values?.length) return values.map((name) => names[name]).join(', ')
  return props.local ? t('transcoding.default') : Object.values(names).join(', ')
}

const incompatible = computed(() =>
  Object.keys(codecs).some((key) => !effectiveCodecs(key, model.value, props.defaults).length),
)

function set(key, value) {
  const next = { ...model.value, [key]: value }
  if (props.local && value == null) delete next[key]
  model.value = next
}
</script>

<style scoped lang="scss">
.transcode-options {
  container: options / inline-size;
  min-width: 0;
  display: grid;
  gap: 20px;
}
.format-group {
  min-width: 0;
  h3 {
    margin: 0;
    font-size: 15px;
    font-weight: 600;
    line-height: 1.45;
    letter-spacing: normal;
  }
  p {
    margin: 4px 0 0;
    color: var(--muted);
    font-size: 13px;
    line-height: 1.5;
  }
}
.runtime {
  font-size: 12px;
  color: var(--muted);
}
.fields {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 16px;
  align-items: start;
  margin-top: 15px;
  > * {
    min-width: 0;
  }
  .full {
    grid-column: 1 / -1;
  }
  :deep(.q-field__native > span) {
    max-width: 100%;
    overflow-wrap: anywhere;
    white-space: normal;
  }
}
.reset {
  text-align: right;
}
@container options (min-width: 631px) {
  .fields {
    grid-template-columns: repeat(3, minmax(0, 1fr));
  }
}
@container options (min-width: 410px) and (max-width: 630px) {
  .fields {
    grid-template-columns: repeat(2, minmax(0, 1fr));
    > :nth-child(3) {
      grid-column: 1 / -1;
    }
  }
}
</style>
