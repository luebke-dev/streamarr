<template>
  <div>
    <SettingsForm
      track-changes
      :label="t('common.save')"
      :load="() => getScoring(mediaType)"
      :save="(values) => saveScoring(mediaType, values)"
      @dirty="$emit('dirty', $event)"
      @saving="$emit('saving', $event)"
    >
      <template #default="{ values, saving }">
        <div class="settings-panel">
          <h2>{{ t('scoringRules.title') }}</h2>
          <p class="form-note">{{ t('scoringRules.description') }}</p>
        </div>
        <div class="admin-card rule-list">
          <template v-for="group in groups(values)" :key="group.key">
            <q-expansion-item
              :icon="group.icon"
              :label="t('scoringRules.' + group.key)"
              :caption="summary(group)"
              :model-value="expanded === group.key"
              @update:model-value="expanded = $event ? group.key : ''"
            >
              <div class="weights">
                <WeightRow
                  v-for="[key, label] in group.fields"
                  :key="key"
                  v-model="group.data[key]"
                  :label="label"
                  :busy="saving"
                  @invalid="expanded = group.key"
                />
              </div>
            </q-expansion-item>
            <q-separator />
          </template>
          <q-expansion-item
            :model-value="expanded === 'groups'"
            @update:model-value="expanded = $event ? 'groups' : ''"
            icon="mdi-account-group-outline"
            :label="t('scoringRules.groups')"
            :caption="
              t('scoringRules.groupCount', {
                trusted: values.trusted_groups.length,
                blocked: values.blocked_groups.length,
              })
            "
          >
            <div class="fields q-pa-md">
              <q-select
                v-for="[key, label] in lists"
                :key="key"
                v-model="values[key]"
                :disable="saving"
                multiple
                use-chips
                use-input
                new-value-mode="add-unique"
                outlined
                dense
                :label="t('scoringRules.' + label)"
                :hint="t('scoringRules.' + label + 'Hint')"
              />
            </div>
          </q-expansion-item>
        </div>
      </template>
      <template #actions="{ apply, saving }">
        <ResetRulesButton
          :disable="saving"
          :label="t('qualityProfile.resetDefault')"
          :title="t('scoringRules.resetTitle')"
          :message="t('scoringRules.resetConfirm')"
          @confirm="apply(() => resetScoring(mediaType))"
        />
      </template>
    </SettingsForm>
  </div>
</template>

<script setup>
import { ref } from 'vue'
import { useI18n } from 'vue-i18n'
import SettingsForm from '../configuration/SettingsForm.vue'
import { getScoring, resetScoring, saveScoring } from './libraryAdminService'
import ResetRulesButton from './ResetRulesButton.vue'
import WeightRow from './WeightRow.vue'

defineProps({ mediaType: { type: String, required: true } })
defineEmits(['dirty', 'saving'])
const { t } = useI18n()
const expanded = ref('')
const lists = [
  ['trusted_groups', 'trustedGroups'],
  ['blocked_groups', 'blockedGroups'],
]
const rows = [
  ['resolution', 'mdi-monitor-screenshot'],
  ['source', 'mdi-disc'],
  ['codec', 'mdi-video-outline'],
  ['audio', 'mdi-volume-high'],
]
const labels = {
  bluray: 'Blu-ray',
  webrip: 'WEBRip',
  'web-dl': 'WEB-DL',
  remux: 'Remux',
  screener: 'Screener',
  truehd: 'TrueHD',
  atmos: 'Atmos',
  'dts-hd': 'DTS-HD',
}

function groups(data) {
  const groups = rows.map(([key, icon]) => ({
    key,
    icon,
    data: data[key],
    fields: Object.keys(data[key]).map((id) => [
      id,
      key === 'resolution' ? id : labels[id] || id.toUpperCase(),
    ]),
  }))
  const bonuses = [
    ['hdr_bonus', 'HDR'],
    ['dolby_vision_bonus', 'Dolby Vision'],
    ['remux_bonus', 'Remux'],
    ['proper_bonus', 'PROPER'],
    ['repack_bonus', 'REPACK'],
    ['trusted_group_bonus', t('scoringRules.trustedGroupBonus')],
  ].filter(([key]) => key in data)
  return [
    ...groups,
    { key: 'bonuses', icon: 'mdi-star-plus-outline', data, fields: bonuses },
    {
      key: 'languageSection',
      icon: 'mdi-translate',
      data,
      fields: [
        ['language_match_bonus', t('scoringRules.languageMatchBonus')],
        ['language_mismatch_penalty', t('scoringRules.languageMismatchPenalty')],
      ],
    },
  ]
}
function summary({ fields, data }) {
  return fields
    .slice(0, 3)
    .map(
      ([key, label]) =>
        label +
        '\u00a0(' +
        (key === 'language_mismatch_penalty' && data[key] ? '−' : '') +
        data[key] +
        ')',
    )
    .join(' · ')
}
</script>

<style scoped>
.weights {
  padding: 6px clamp(14px, 3cqi, 24px) 18px;
  display: grid;
  gap: 12px;
}
</style>
