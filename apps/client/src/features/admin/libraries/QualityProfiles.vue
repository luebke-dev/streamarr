<template>
  <div>
    <div class="profile-tabs">
      <q-btn-toggle
        v-model="active"
        :options="options"
        no-caps
        unelevated
        spread
        color="grey-10"
        toggle-color="primary"
        :disable="saving"
        :aria-label="t('qualityProfile.title')"
      />
    </div>
    <q-linear-progress v-if="loading" indeterminate />
    <q-banner v-else-if="error" rounded class="bg-grey-10 text-warning" role="alert">
      {{ t('adminSettings.errors.loadFailed') }}
      <template #action
        ><q-btn flat no-caps :label="t('common.retry')" @click="refresh"
      /></template>
    </q-banner>
    <template v-else-if="qualities" v-for="variant in opened" :key="variant">
      <SettingsForm
        v-show="active === variant"
        :ref="(form) => (forms[variant] = form)"
        track-changes
        :label="t('common.save')"
        :load="() => load(variant)"
        :save="(values) => save(variant, values)"
        @dirty="mark(variant, $event)"
        @saving="setSaving"
      >
        <template #default="{ values }">
          <QualityProfilePanel
            :profile="values"
            :qualities="qualities"
            :busy="saving"
            :variant="variant"
          />
        </template>
        <template #actions="{ apply }">
          <ResetRulesButton
            :disable="saving"
            :label="
              t(
                variant === 'favorites'
                  ? 'qualityProfile.clearFavorites'
                  : 'qualityProfile.resetDefault',
              )
            "
            :title="t('qualityProfile.resetTitle')"
            :message="
              t(
                variant === 'favorites'
                  ? 'qualityProfile.clearFavoritesConfirm'
                  : 'qualityProfile.resetConfirm',
              )
            "
            @confirm="apply(() => reset(variant))"
          />
        </template>
      </SettingsForm>
    </template>
  </div>
</template>
<script setup>
import { computed, reactive, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import SettingsForm from '../configuration/SettingsForm.vue'
import { useAsyncResource } from 'src/shared/composables/useAsyncResource'
import {
  getQualityLadder,
  getQualityProfile,
  resetQualityProfile,
  saveQualityProfile,
} from './libraryAdminService'
import QualityProfilePanel from './QualityProfilePanel.vue'
import ResetRulesButton from './ResetRulesButton.vue'
import { completeProfile, qualityTarget } from './qualityProfile'

const props = defineProps({ library: { type: String, required: true } })
const emit = defineEmits(['dirty', 'saving'])
const { t } = useI18n()
const {
  data: qualities,
  loading,
  error,
  refresh,
} = useAsyncResource(() => getQualityLadder(props.library), { immediate: true })
const active = ref('standard')
const opened = reactive(new Set())
const dirty = reactive(new Set())
const forms = {}
let favoritesRefreshPending = false
const saving = ref(false)
const options = computed(() =>
  ['standard', 'favorites'].map((value) => ({
    value,
    label: t(value === 'standard' ? 'qualityProfile.tabStandard' : 'qualityProfile.tabFavorites'),
    iconRight: dirty.has(value) ? 'mdi-circle-small' : undefined,
  })),
)
watch(active, (variant) => opened.add(variant), { immediate: true })
function setSaving(value) {
  saving.value = value
  emit('saving', value)
}
function mark(variant, changed) {
  if (changed) dirty.add(variant)
  else dirty.delete(variant)
  if (variant === 'favorites' && !changed && favoritesRefreshPending) refreshFavorites()
  emit('dirty', dirty.size > 0)
}
async function load(variant) {
  return completeProfile(
    await getQualityProfile(props.library, { favorites: variant === 'favorites' }),
    qualities.value,
  )
}
// Favorites can inherit the standard. Keep a draft intact until the admin discards it.
function refreshFavorites() {
  favoritesRefreshPending = dirty.has('favorites')
  if (!favoritesRefreshPending) forms.favorites?.reload()
}
async function save(variant, values) {
  const { target: cutoff } = qualityTarget(values)
  const profile = await saveQualityProfile(
    props.library,
    {
      ...values,
      cutoff,
      minimum_score: values.minimum_score === '' ? null : values.minimum_score,
      target_score: values.target_score === '' ? null : values.target_score,
    },
    variant === 'favorites',
  )
  if (variant === 'standard') refreshFavorites()
  else favoritesRefreshPending = false
  return completeProfile(profile, qualities.value)
}
async function reset(variant) {
  const result = await resetQualityProfile(props.library, variant === 'favorites')
  if (variant === 'favorites') return load(variant)
  refreshFavorites()
  return completeProfile(result, qualities.value)
}
</script>
<style scoped>
.profile-tabs {
  width: min(100%, 400px);
  margin-bottom: 14px;
}
.profile-tabs .q-btn-toggle {
  border-radius: 10px;
}
.profile-tabs :deep(.q-btn) {
  min-height: 42px;
}
</style>
