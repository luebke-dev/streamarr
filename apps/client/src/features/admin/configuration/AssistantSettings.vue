<template>
  <div>
    <SettingsForm
      ref="form"
      :load="load"
      :save="save"
      :label="t('common.save')"
      track-changes
      @dirty="changed"
      v-slot="{ values, saving }"
    >
      <div class="fields">
        <q-input
          outlined
          dense
          v-model.trim="values.config.endpoint"
          :disable="busy || saving"
          :label="t('assistant.endpoint')"
          placeholder="https://models.example.org/v1"
          autocomplete="off"
          @update:model-value="resetCheck"
        />
        <q-input
          outlined
          dense
          type="password"
          v-model="values.secret"
          autocomplete="new-password"
          :label="t('assistant.secret')"
          :placeholder="values.has_secret && !values.clear_secret ? t('assistant.saved') : ''"
          :disable="busy || saving || values.clear_secret"
          @update:model-value="resetCheck"
        />
      </div>
      <div class="row items-center q-gutter-sm">
        <q-btn
          outline
          no-caps
          icon="mdi-connection"
          :label="t('assistant.connect')"
          :disable="busy || saving || !values.config.endpoint"
          :loading="testing === 'connection'"
          @click="test(values)"
        />
        <q-checkbox
          v-if="values.has_secret"
          dense
          v-model="values.clear_secret"
          :label="t('assistant.forget')"
          :disable="busy || saving"
          @update:model-value="resetCheck"
        />
        <span role="status" v-if="models !== null">{{
          models.length ? t('assistant.available', { count: models.length }) : t('assistant.manual')
        }}</span>
      </div>
      <div v-for="name in features" :key="name" class="feature-section">
        <q-toggle
          :model-value="values.config[name].enabled"
          :aria-describedby="'assistant-info-' + name"
          @update:model-value="setFeatureEnabled(values.config, name, $event)"
          :disable="busy || saving"
          dense
          :label="t('assistant.' + name + '.title')"
          class="text-weight-bold"
        />
        <p :id="'assistant-info-' + name" class="text-grey-5 q-mt-sm">
          {{ t('assistant.' + name + '.disclosure') }}
        </p>
        <AssistantFeature
          :options="values.config[name]"
          :feature="name"
          :models="models ?? []"
          :disabled="busy || saving"
          :default-prompt="values.defaults[name].prompt"
          @change="results[name] = null"
        />
        <q-expansion-item
          dense
          :label="t('assistant.try')"
          icon="mdi-flask-outline"
          class="q-mt-sm"
        >
          <div class="q-pa-sm q-gutter-y-md">
            <q-input
              dense
              outlined
              v-model="samples[name]"
              autogrow
              maxlength="1500"
              :label="t('assistant.sample')"
              :hint="t('assistant.' + name + '.hint')"
              :disable="busy || saving"
              @update:model-value="results[name] = null"
            />
            <q-btn
              outline
              no-caps
              :label="t('assistant.run')"
              :loading="testing === name"
              :disable="
                busy ||
                saving ||
                !values.config.endpoint ||
                !samples[name] ||
                !values.config[name].model
              "
              @click="test(values, name)"
            />
            <q-banner
              v-if="results[name]"
              rounded
              class="bg-grey-10 text-body2 result"
              role="status"
            >
              {{ results[name] }}
            </q-banner>
          </div>
        </q-expansion-item>
      </div>
      <q-banner v-if="problem" rounded class="bg-grey-10 text-warning q-mt-md" role="alert">{{
        problem
      }}</q-banner>
    </SettingsForm>
    <DescriptionJobs ref="translations" :active="active" :dirty="dirty" :enabled="enabled" />
  </div>
</template>

<script setup>
import { computed, reactive, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import DescriptionJobs from './DescriptionJobs.vue'
import SettingsForm from './SettingsForm.vue'
import AssistantFeature from './AssistantFeature.vue'
import { fetchAssistant, saveAssistant, tryAssistant, assistantError } from './assistantService'

defineProps({ active: Boolean })
const emit = defineEmits(['dirty'])
const { t, te } = useI18n()
const translations = ref(null)
const features = ['translation', 'installation']
const form = ref(null)
const samples = reactive({
  translation: 'A traveller returns home after a long journey.',
  installation: 'Setup requires an administrator password.',
})
const results = reactive({})
const models = ref(null)
const problem = ref('')
const dirty = ref(false)
const testing = ref('')
const busy = computed(() => !!testing.value)
const enabled = ref(false)
function setFeatureEnabled(config, name, on) {
  config[name].enabled = on
  if (name === 'installation' && !on) config.installation.automatic = false
}
function resetCheck() {
  models.value = null
  features.forEach((key) => {
    results[key] = null
  })
  problem.value = ''
}
function changed(value) {
  dirty.value = value
  emit('dirty', value)
  if (!value) resetCheck()
}
const explain = (code) => assistantError(code, t, te)
function prepare(data) {
  enabled.value = data.config.translation.enabled
  resetCheck()
  return { ...data, secret: '', clear_secret: false }
}
async function load() {
  return prepare(await fetchAssistant())
}
async function save(values) {
  try {
    const saved = await saveAssistant(values)
    await translations.value?.refresh()
    return prepare(saved)
  } catch (error) {
    problem.value = explain(error.response?.data?.detail)
    throw error
  }
}
async function test(values, name) {
  if (busy.value) return
  testing.value = name || 'connection'
  problem.value = ''
  if (name) results[name] = null
  try {
    const result = await tryAssistant(values, name, samples[name])
    if (!name) models.value = result.models ?? []
    else results[name] = name === 'installation' ? t('assistant.safe') : result.sample
  } catch (error) {
    problem.value = explain(error.response?.data?.detail)
  } finally {
    testing.value = ''
  }
}
defineExpose({ reload: () => form.value?.reload() })
</script>

<style scoped>
.result {
  overflow-wrap: anywhere;
  white-space: pre-wrap;
}
</style>
