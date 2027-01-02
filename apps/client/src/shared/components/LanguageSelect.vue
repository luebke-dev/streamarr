<template>
  <div>
    <q-select
      v-model="model"
      :options="options"
      :option-label="languageLabel"
      :multiple="multiple"
      :use-chips="multiple"
      emit-value
      map-options
      outlined
      dense
      v-bind="$attrs"
    >
      <template v-if="prependIcon" #prepend>
        <q-icon :name="prependIcon" />
      </template>
      <template #option="{ opt, itemProps }">
        <q-item v-bind="itemProps">
          <q-item-section v-if="opt.flag" avatar>
            <span class="text-h6">{{ opt.flag }}</span>
          </q-item-section>
          <q-item-section>{{ opt.label }}</q-item-section>
        </q-item>
      </template>
    </q-select>
    <q-list v-if="multiple && model?.length > 1" dense class="q-mt-sm">
      <q-item v-for="(code, index) in model" :key="code" dense class="q-pa-none">
        <q-item-section avatar style="min-width: 28px">
          <q-badge color="primary" :label="index + 1" />
        </q-item-section>
        <q-item-section>{{ getMediaLanguageLabel(code) }}</q-item-section>
        <q-item-section side>
          <div class="row no-wrap">
            <q-btn
              v-for="direction in [-1, 1]"
              :key="direction"
              type="button"
              flat
              dense
              round
              size="sm"
              :icon="direction < 0 ? 'mdi-arrow-up' : 'mdi-arrow-down'"
              :aria-label="
                t(direction < 0 ? 'common.moveUp' : 'common.moveDown', {
                  name: getMediaLanguageLabel(code),
                })
              "
              :disable="!model[index + direction]"
              @click="move(index, direction)"
            />
          </div>
        </q-item-section>
      </q-item>
    </q-list>
  </div>
</template>

<script setup>
import { useI18n } from 'vue-i18n'
import { getMediaLanguageLabel, languageLabel } from 'src/shared/utils/mediaLanguages'

defineOptions({ inheritAttrs: false })
defineProps({
  options: { type: Array, required: true },
  multiple: Boolean,
  prependIcon: String,
})
const model = defineModel({ type: [Array, String], default: null })
const { t } = useI18n()

function move(index, direction) {
  const next = [...model.value]
  const to = index + direction
  if (!next[to]) return
  next.splice(to, 0, ...next.splice(index, 1))
  model.value = next
}
</script>
