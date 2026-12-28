<template>
  <div class="fields" @input="emit('change')">
    <q-input
      v-model.trim="settings.model"
      dense
      outlined
      :disable="disabled"
      :label="t('assistant.model')"
      maxlength="200"
      hide-bottom-space
      :rules="[(value) => !settings.enabled || !!value || t('assistant.error.missing_model')]"
    >
      <template v-if="models.length" #append>
        <q-btn
          round
          flat
          dense
          icon="mdi-chevron-down"
          :aria-label="t('assistant.choose')"
          :disable="disabled"
        >
          <q-menu max-height="280px">
            <q-list
              ><q-item
                v-for="id in models"
                :key="id"
                clickable
                v-close-popup
                @click="select('model', id)"
              >
                <q-item-section>{{ id }}</q-item-section>
              </q-item></q-list
            >
          </q-menu>
        </q-btn>
      </template>
    </q-input>
    <q-select
      v-if="translation"
      v-model="settings.languages"
      multiple
      use-input
      use-chips
      dense
      outlined
      input-debounce="0"
      :options="languages"
      :disable="disabled"
      :max-values="10"
      :label="t('assistant.languages')"
      new-value-mode="add-unique"
      @update:model-value="emit('change')"
    />
    <q-input
      v-for="limit in limits"
      :key="limit.key"
      v-model.number="settings[limit.key]"
      dense
      outlined
      :label="t('assistant.' + limit.key)"
      :disable="disabled"
      type="number"
      step="1"
      :min="limit.min"
      :max="limit.max"
      hide-bottom-space
      :rules="[
        (n) =>
          (Number.isInteger(n) && n >= limit.min && n <= limit.max) || t('assistant.range', limit),
      ]"
    />
  </div>
  <template v-if="!translation">
    <q-toggle
      v-model="settings.share_screenshots"
      :label="t('assistant.consent')"
      :disable="disabled"
      @update:model-value="
        (yes) => {
          if (!yes) settings.automatic = false
          emit('change')
        }
      "
    />
    <q-toggle
      v-model="settings.automatic"
      :label="t('assistant.automatic')"
      :disable="disabled || !settings.share_screenshots"
    />
  </template>
  <q-input
    v-model="settings.prompt"
    dense
    outlined
    autogrow
    maxlength="4000"
    :disable="disabled"
    class="q-mt-sm"
    :label="t('assistant.prompt')"
    @update:model-value="emit('change')"
  >
    <template #append>
      <q-btn
        flat
        dense
        round
        icon="mdi-restore"
        :disable="disabled || settings.prompt === defaultPrompt"
        :title="t('assistant.reset')"
        :aria-label="t('assistant.reset')"
        @click="select('prompt', defaultPrompt)"
      />
    </template>
  </q-input>
</template>
<script setup>
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
const props = defineProps({
  options: { type: Object, required: true },
  feature: { type: String, required: true },
  defaultPrompt: { type: String, required: true },
  models: { type: Array, required: true },
  disabled: Boolean,
})
const emit = defineEmits(['change'])
const { t } = useI18n()
const settings = computed(() => props.options)
function select(key, value) {
  settings.value[key] = value
  emit('change')
}
const translation = computed(() => props.feature === 'translation')
const languages = ['de', 'en', 'fr', 'es', 'it', 'pt', 'pl', 'ja', 'zh', 'ko', 'nl', 'ru']
const limits = computed(() => [
  { key: 'timeout_seconds', min: 2, max: 90 },
  { key: 'max_tokens', min: 64, max: 4096 },
  ...(translation.value
    ? []
    : [
        { key: 'max_steps', min: 1, max: 40 },
        { key: 'max_minutes', min: 1, max: 180 },
      ]),
])
</script>
